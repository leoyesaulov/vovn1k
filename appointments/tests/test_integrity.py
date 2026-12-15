"""
Тесты правил целостности записей по итогам аудита: отмена и изменение оплаченных
записей, единое правило «оплачена», двойная запись клиента на одно время,
окно слотов администратора и разбор идентификаторов из адреса.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse

from appointments import services
from appointments.models import Appointment
from appointments.views_admin import AdminAppointmentForm, free_slot_choices
from audit.models import AuditEvent
from payments.models import Payment
from schedule.services import horizon_date

from .factories import day_after, make_admin, make_appointment, make_client, make_doctor, make_service, make_slot


def pay(appt, kind="service", status="paid"):
    return Payment.objects.create(
        appointment=appt, kind=kind, amount=appt.price, status=status, external_id=f"t-{appt.pk}-{kind}-{status}"
    )


class Fixture(TestCase):
    def setUp(self):
        self.service = make_service("Первичный приём", 1500)
        self.other_service = make_service("Повторный приём", 1000)
        self.doctor = make_doctor("Петров", services=[self.service, self.other_service])
        self.doctor2 = make_doctor("Сидоров", services=[self.service])
        self.day = day_after(2)
        self.slot10 = make_slot(self.doctor, self.day, "10:00")
        self.slot1030 = make_slot(self.doctor, self.day, "10:30")
        self.patient = make_client("Смирнов")
        self.admin = make_admin()
        self.appt = make_appointment(self.patient, self.slot10, self.service)


class PaidCancelTests(Fixture):
    def test_doctor_cannot_cancel_paid_appointment(self):
        pay(self.appt)
        with self.assertRaisesMessage(services.BookingError, "только администратор"):
            services.cancel(self.appt, self.doctor.user)
        self.client.force_login(self.doctor.user)
        page = self.client.get(reverse("appointments:doctor_list"), {"date": self.day.isoformat()})
        self.assertNotContains(page, reverse("appointments:doctor_cancel", args=[self.appt.pk]))
        self.assertContains(page, "отмена через администратора")
        response = self.client.post(reverse("appointments:doctor_cancel", args=[self.appt.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "не отменена")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CREATED)

    def test_doctor_cannot_cancel_visit_paid_appointment(self):
        pay(self.appt, kind="visit")
        with self.assertRaises(services.BookingError):
            services.cancel(self.appt, self.doctor.user)

    def test_doctor_cancels_unpaid_appointment(self):
        services.cancel(self.appt, self.doctor.user)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)


class ChangeTests(Fixture):
    def test_admin_cannot_change_service_of_paid_appointment(self):
        pay(self.appt)
        with self.assertRaisesMessage(services.BookingError, "сначала оформите возврат"):
            services.change(self.appt, self.slot10.pk, self.other_service.pk, actor=self.admin)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.service, self.service)
        self.assertEqual(self.appt.price, 1500)
        # Перенос оплаченной записи администратором по-прежнему возможен
        services.change(self.appt, self.slot1030.pk, self.service.pk, actor=self.admin)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.slot, self.slot1030)

    def test_admin_form_shows_refund_message(self):
        pay(self.appt)
        self.client.force_login(self.admin)
        response = self.client.post(reverse("payments:admin_appointment_edit", args=[self.appt.pk]), {
            "doctor": self.doctor.pk, "slot": self.slot10.pk, "service": self.other_service.pk, "comment": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "сначала оформите возврат")

    def test_admin_can_change_service_when_only_visit_paid(self):
        pay(self.appt, kind="visit")
        services.change(self.appt, self.slot10.pk, self.other_service.pk, actor=self.admin)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.service, self.other_service)
        self.assertEqual(self.appt.price, 1000)

    def test_noop_edit_keeps_status_and_writes_no_audit(self):
        services.change(self.appt, self.slot10.pk, self.service.pk, "", actor=self.patient)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CREATED)
        self.assertFalse(AuditEvent.objects.filter(action="appointment.change").exists())
        # Изменение только комментария — это изменение
        services.change(self.appt, self.slot10.pk, self.service.pk, "Боль в горле", actor=self.patient)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CHANGED)
        self.assertEqual(AuditEvent.objects.filter(action="appointment.change").count(), 1)

    def test_noop_edit_through_client_form(self):
        self.client.force_login(self.patient)
        response = self.client.post(reverse("appointments:edit", args=[self.appt.pk]), {
            "doctor": self.doctor.pk, "service": self.service.pk, "date": self.day.isoformat(),
            "slot": self.slot10.pk, "comment": "", "save": "1",
        })
        self.assertEqual(response.status_code, 302)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CREATED)


class IsPaidTests(Fixture):
    def test_visit_payment_counts_as_paid(self):
        self.assertFalse(Appointment.objects.get(pk=self.appt.pk).is_paid)
        pay(self.appt, kind="visit")
        appt = Appointment.objects.get(pk=self.appt.pk)
        self.assertTrue(appt.is_paid)
        self.assertFalse(appt.is_service_paid)
        prefetched = Appointment.objects.prefetch_related("payments").get(pk=self.appt.pk)
        self.assertTrue(prefetched.is_paid)

    def test_refunded_or_error_is_not_paid(self):
        pay(self.appt, status="refunded")
        pay(self.appt, kind="visit", status="error")
        self.assertFalse(Appointment.objects.get(pk=self.appt.pk).is_paid)

    def test_my_list_label_and_delete_agree(self):
        pay(self.appt, kind="visit")
        self.client.force_login(self.patient)
        page = self.client.get(reverse("appointments:my"))
        self.assertContains(page, "Оплачена")
        self.assertNotContains(page, reverse("appointments:delete", args=[self.appt.pk]))
        # Услуга ещё не оплачена — кнопка «Оплатить» остаётся
        self.assertContains(page, reverse("payments:pay", args=[self.appt.pk]))


class ClientDoubleBookingTests(Fixture):
    def setUp(self):
        super().setUp()
        self.same_time = make_slot(self.doctor2, self.day, "10:00")

    def test_book_same_time_other_doctor_refused(self):
        with self.assertRaisesMessage(services.BookingError, "уже есть другая запись"):
            services.book(self.patient, self.same_time.pk, self.service.pk)
        self.assertFalse(Appointment.objects.filter(slot=self.same_time).exists())
        # Другой клиент на это время записывается
        services.book(make_client("Кузнецов"), self.same_time.pk, self.service.pk)

    def test_book_allowed_after_cancel(self):
        services.cancel(self.appt, self.patient)
        services.book(self.patient, self.same_time.pk, self.service.pk)

    def test_change_to_same_time_other_doctor_refused(self):
        other = make_appointment(self.patient, make_slot(self.doctor2, self.day, "12:00"))
        with self.assertRaisesMessage(services.BookingError, "уже есть другая запись"):
            services.change(other, self.same_time.pk, self.service.pk, actor=self.patient)

    def test_admin_booking_refused(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("payments:admin_appointment_new"), {
            "client": self.patient.pk, "doctor": self.doctor2.pk, "slot": self.same_time.pk,
            "service": self.service.pk, "comment": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "уже есть другая запись")

    def test_restore_refused_when_client_booked_same_time(self):
        services.cancel(self.appt, self.patient)
        services.book(self.patient, self.same_time.pk, self.service.pk)
        with self.assertRaisesMessage(services.BookingError, "уже есть другая запись"):
            services.restore(self.appt, self.patient)


class AdminSlotListTests(Fixture):
    def test_last_horizon_day_included(self):
        last = make_slot(self.doctor, horizon_date(), "20:30")
        beyond = make_slot(self.doctor, horizon_date() + timedelta(days=1), "07:00")
        offered = [pk for _, group in free_slot_choices(self.doctor)[1:] for pk, _ in group]
        self.assertIn(last.pk, offered)
        self.assertNotIn(beyond.pk, offered)
        self.assertNotIn(self.slot10.pk, offered)  # занято
        # Текущее время редактируемой записи остаётся в списке
        offered = [pk for _, group in free_slot_choices(self.doctor, self.slot10)[1:] for pk, _ in group]
        self.assertIn(self.slot10.pk, offered)

    def test_inactive_doctor_hidden_except_current(self):
        self.doctor2.user.is_active = False
        self.doctor2.user.save()
        form = AdminAppointmentForm()
        self.assertNotIn(self.doctor2, form.fields["doctor"].queryset)
        appt2 = make_appointment(make_client("Кузнецов"), make_slot(self.doctor2, self.day, "11:00"))
        form = AdminAppointmentForm(appointment=appt2, initial={"doctor": self.doctor2.pk})
        self.assertIn(self.doctor2, form.fields["doctor"].queryset)
        self.assertNotIn(self.doctor2, AdminAppointmentForm(appointment=self.appt).fields["doctor"].queryset)


class UnicodeDigitsTests(Fixture):
    """«²».isdigit() истинно, но int("²") падает — такие значения не должны давать 500."""

    def test_booking_page(self):
        self.client.force_login(self.patient)
        for params in ({"slot": "²"}, {"doctor": "²"}, {"service": "²"}, {"slot": "١"}):
            self.assertEqual(self.client.get(reverse("appointments:new"), params).status_code, 200, params)

    def test_options_json(self):
        self.client.force_login(self.patient)
        response = self.client.get(reverse("appointments:options"), {"doctor": "²"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["services"], [])

    def test_catalog_specialty(self):
        response = self.client.get(reverse("catalog:doctors"), {"specialty": "²"})
        self.assertEqual(response.status_code, 200)

    def test_schedule_booking_post(self):
        self.client.force_login(self.patient)
        url = reverse("schedule:doctor_schedule", args=[self.doctor.pk])
        response = self.client.post(url, {"slot": "²", "service": self.service.pk, "day": self.day.isoformat()})
        self.assertEqual(response.status_code, 302)

    def test_admin_form_doctor(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("payments:admin_appointment_new"), {"doctor": "²"})
        self.assertEqual(response.status_code, 200)
        response = self.client.get(reverse("appointments:admin_list"), {"q": "Смирнов ²²²²"})
        self.assertEqual(response.status_code, 200)
