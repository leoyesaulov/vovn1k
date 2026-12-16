"""
Тесты записи на приём по тест-кейсам ЛР №4: TC-04 (запись клиента),
TC-05 (запись на занятое время), а также правила ФТ-4/ФТ-9, доступ и отмена удаления.
"""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from appointments import services
from appointments.models import Appointment
from audit.models import AuditEvent
from payments.models import Payment
from schedule.services import horizon_date, week_start

from .factories import (
    day_after, make_admin, make_appointment, make_client, make_doctor, make_service, make_slot,
)


class BookingFixture(TestCase):
    def setUp(self):
        self.service = make_service("Первичный приём", 1500)
        self.other_service = make_service("Ультразвуковое исследование", 2500)
        self.doctor = make_doctor("Петров", services=[self.service])
        self.day = day_after(1)
        self.slot10 = make_slot(self.doctor, self.day, "10:00")
        self.slot1030 = make_slot(self.doctor, self.day, "10:30")
        self.client_a = make_client("Смирнов")
        self.client_b = make_client("Кузнецов")

    def schedule_url(self):
        return reverse("schedule:doctor_schedule", args=[self.doctor.pk]) + (
            f"?week={week_start(self.day).isoformat()}&day={self.day.isoformat()}"
        )

    def booking_data(self, slot, **extra):
        data = {
            "doctor": self.doctor.pk,
            "service": self.service.pk,
            "date": self.day.isoformat(),
            "slot": slot.pk,
            "comment": "",
            "save": "1",
        }
        data.update(extra)
        return data


class TC04BookingFlowTests(BookingFixture):
    """TC-04: клиент выбирает слот и услугу в расписании и сохраняет запись."""

    def test_full_booking_flow(self):
        self.client.force_login(self.client_a)
        # Шаг 2: открыто расписание, свободные слоты активны
        page = self.client.get(self.schedule_url())
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'value="{self.slot10.pk}"')
        self.assertContains(page, "Записаться")
        # Шаги 5–6: выбран слот 10:00, услуга, комментарий → «Запись на приём» с подставленными данными
        response = self.client.post(
            reverse("schedule:doctor_schedule", args=[self.doctor.pk]),
            {"slot": self.slot10.pk, "service": self.service.pk, "comment": "Боль в горле",
             "week": week_start(self.day).isoformat(), "day": self.day.isoformat()},
        )
        self.assertEqual(response.status_code, 302)
        target = response["Location"]
        self.assertTrue(target.startswith(reverse("appointments:new")))
        self.assertNotIn("Боль", target)  # комментарий не передаётся в адресе
        form_page = self.client.get(target)
        self.assertEqual(form_page.status_code, 200)
        form = form_page.context["form"]
        self.assertEqual(form.initial["slot"], self.slot10.pk)
        self.assertEqual(form.initial["doctor"], self.doctor.pk)
        self.assertEqual(form.initial["service"], self.service.pk)
        self.assertEqual(form.initial["date"], self.day)
        self.assertContains(form_page, "Боль в горле")
        self.assertContains(form_page, "Сохранить запись")
        # Шаг 7: после сохранения — «Мои записи», статус «Создана», оплата «Не оплачена»
        saved = self.client.post(
            reverse("appointments:new"), self.booking_data(self.slot10, comment="Боль в горле"), follow=True
        )
        self.assertRedirects(saved, reverse("appointments:my"))
        appt = Appointment.objects.get()
        self.assertEqual(appt.client, self.client_a)
        self.assertEqual(appt.status, Appointment.Status.CREATED)
        self.assertEqual(appt.comment, "Боль в горле")
        self.assertEqual(appt.price, self.service.price)
        self.assertContains(saved, "Создана")
        self.assertContains(saved, "Не оплачена")
        self.assertContains(saved, "Оплатить")
        self.assertTrue(AuditEvent.objects.filter(action="appointment.create").exists())
        # В расписании врача слот 10:00 занят (неактивен)
        page = self.client.get(self.schedule_url())
        slots = {i["slot"].pk: i["state"] for i in page.context["current_day"]["slots"]}
        self.assertEqual(slots[self.slot10.pk], "busy")
        self.assertEqual(slots[self.slot1030.pk], "free")

    def test_guest_is_sent_to_login_and_returns_to_booking(self):
        response = self.client.post(
            reverse("schedule:doctor_schedule", args=[self.doctor.pk]),
            {"slot": self.slot10.pk, "service": self.service.pk, "comment": "Кашель"},
        )
        self.assertEqual(response.status_code, 302)
        location = urlparse(response["Location"])
        self.assertEqual(location.path, reverse("accounts:login"))
        next_url = parse_qs(location.query)["next"][0]
        self.assertTrue(next_url.startswith(reverse("appointments:new")))
        # Вход клиента и возврат к записи: выбор и комментарий сохранились
        login = self.client.post(
            reverse("accounts:login"), {"login": self.client_a.email, "password": "Passw0rd1", "next": next_url}
        )
        self.assertRedirects(login, next_url, fetch_redirect_response=False)
        page = self.client.get(next_url)
        self.assertEqual(page.context["form"].initial["slot"], self.slot10.pk)
        self.assertContains(page, "Кашель")

    def test_doctor_sees_schedule_without_booking(self):
        self.client.force_login(self.doctor.user)
        page = self.client.get(self.schedule_url())
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context["can_book"])
        self.assertContains(page, "Запись на приём доступна только клиентам")
        response = self.client.post(
            reverse("schedule:doctor_schedule", args=[self.doctor.pk]),
            {"slot": self.slot10.pk, "service": self.service.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Appointment.objects.exists())

    def test_schedule_post_without_slot_returns_back(self):
        self.client.force_login(self.client_a)
        response = self.client.post(
            reverse("schedule:doctor_schedule", args=[self.doctor.pk]), {"service": self.service.pk}, follow=True
        )
        self.assertContains(response, "Выберите свободное время приёма")

    def test_new_form_for_doctor_without_slot(self):
        self.client.force_login(self.client_a)
        page = self.client.get(reverse("appointments:new") + f"?doctor={self.doctor.pk}&date={self.day.isoformat()}")
        self.assertEqual(page.status_code, 200)
        choices = [str(v) for v, _ in page.context["form"].fields["slot"].widget.choices]
        self.assertIn(str(self.slot10.pk), choices)
        self.assertIn(str(self.slot1030.pk), choices)


class TC05DoubleBookingTests(BookingFixture):
    """TC-05: второй клиент не может записаться на занятое время (ФТ-9)."""

    def test_second_client_gets_time_taken_and_books_other_slot(self):
        self.client.force_login(self.client_a)
        first = self.client.post(reverse("appointments:new"), self.booking_data(self.slot10))
        self.assertRedirects(first, reverse("appointments:my"))

        self.client.force_login(self.client_b)
        second = self.client.post(reverse("appointments:new"), self.booking_data(self.slot10, comment="Мой комментарий"))
        self.assertEqual(second.status_code, 200)
        self.assertContains(second, "Время уже занято")
        # Введённые данные сохранены, предложено другое свободное время этого дня
        self.assertContains(second, "Мой комментарий")
        alternatives = [s.pk for s in second.context["alternatives"]]
        self.assertEqual(alternatives, [self.slot1030.pk])
        self.assertContains(second, f'name="pick" value="{self.slot1030.pk}"')
        self.assertEqual(Appointment.objects.filter(slot=self.slot10).count(), 1)

        # Без JavaScript: выбор подсказанного времени подставляет его в форму, не сохраняя
        picked = self.client.post(reverse("appointments:new"), dict(self.booking_data(self.slot10), pick=self.slot1030.pk))
        self.assertEqual(picked.status_code, 200)
        self.assertEqual(str(picked.context["form"].initial["slot"]), str(self.slot1030.pk))
        self.assertEqual(Appointment.objects.count(), 1)

        third = self.client.post(reverse("appointments:new"), self.booking_data(self.slot1030))
        self.assertRedirects(third, reverse("appointments:my"))
        self.assertEqual(Appointment.objects.get(slot=self.slot1030).client, self.client_b)
        self.assertEqual(Appointment.objects.get(slot=self.slot10).client, self.client_a)

    def test_db_constraint_forbids_two_active_appointments_on_slot(self):
        make_appointment(self.client_a, self.slot10)
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_appointment(self.client_b, self.slot10)
        # Отменённая запись не мешает новой
        Appointment.objects.update(status=Appointment.Status.CANCELLED)
        make_appointment(self.client_b, self.slot10)
        self.assertEqual(Appointment.objects.filter(slot=self.slot10).exclude(status="cancelled").count(), 1)

    def test_service_layer_rejects_busy_slot(self):
        services.book(self.client_a, self.slot10.pk, self.service.pk)
        with self.assertRaisesMessage(services.BookingError, "Время уже занято"):
            services.book(self.client_b, self.slot10.pk, self.service.pk)


class BookingRulesTests(BookingFixture):
    """Правила записи: горизонт 60 дней, закрытый слот, услуга врача, комментарий."""

    def test_beyond_horizon_rejected(self):
        far_day = horizon_date() + timedelta(days=1)
        far = make_slot(self.doctor, far_day, "10:00")
        with self.assertRaises(services.BookingError):
            services.book(self.client_a, far.pk, self.service.pk)
        self.client.force_login(self.client_a)
        response = self.client.post(
            reverse("appointments:new"), dict(self.booking_data(far), date=far_day.isoformat())
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("date", response.context["form"].errors)
        self.assertFalse(Appointment.objects.exists())

    def test_last_day_of_horizon_allowed(self):
        last = make_slot(self.doctor, horizon_date(), "20:30")
        appt = services.book(self.client_a, last.pk, self.service.pk)
        self.assertEqual(appt.slot, last)

    def test_closed_slot_rejected(self):
        closed = make_slot(self.doctor, self.day, "11:00", is_open=False)
        with self.assertRaisesMessage(services.BookingError, "Время недоступно"):
            services.book(self.client_a, closed.pk, self.service.pk)
        self.client.force_login(self.client_a)
        response = self.client.post(reverse("appointments:new"), self.booking_data(closed))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Время недоступно")
        self.assertFalse(Appointment.objects.exists())

    def test_past_slot_rejected(self):
        past = make_slot(self.doctor, day_after(-1), "10:00")
        with self.assertRaises(services.BookingError):
            services.book(self.client_a, past.pk, self.service.pk)

    def test_service_of_other_doctor_rejected(self):
        with self.assertRaisesMessage(services.BookingError, "Услуга недоступна"):
            services.book(self.client_a, self.slot10.pk, self.other_service.pk)
        self.client.force_login(self.client_a)
        response = self.client.post(
            reverse("appointments:new"), self.booking_data(self.slot10, service=self.other_service.pk)
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Услуга недоступна у выбранного врача")
        self.assertFalse(Appointment.objects.exists())

    def test_slot_of_other_doctor_rejected(self):
        other = make_doctor("Сидоров", services=[self.service])
        foreign = make_slot(other, self.day, "12:00")
        self.client.force_login(self.client_a)
        response = self.client.post(reverse("appointments:new"), self.booking_data(foreign))
        self.assertEqual(response.status_code, 200)
        self.assertIn("slot", response.context["form"].errors)
        self.assertFalse(Appointment.objects.exists())

    def test_comment_longer_than_500_rejected(self):
        with self.assertRaises(services.BookingError):
            services.book(self.client_a, self.slot10.pk, self.service.pk, "x" * 501)
        self.client.force_login(self.client_a)
        response = self.client.post(reverse("appointments:new"), self.booking_data(self.slot10, comment="x" * 501))
        self.assertIn("comment", response.context["form"].errors)
        self.assertFalse(Appointment.objects.exists())

    def test_refresh_button_rebuilds_lists_without_saving(self):
        self.client.force_login(self.client_a)
        response = self.client.post(
            reverse("appointments:new"),
            {"doctor": self.doctor.pk, "date": self.day.isoformat(), "refresh": "1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["form"].errors)
        self.assertFalse(Appointment.objects.exists())
        self.assertContains(response, "10:30")

    def test_options_json(self):
        make_appointment(self.client_a, self.slot10)
        self.client.force_login(self.client_b)
        data = self.client.get(
            reverse("appointments:options"), {"doctor": self.doctor.pk, "date": self.day.isoformat()}
        ).json()
        self.assertEqual([s["id"] for s in data["services"]], [self.service.pk])
        self.assertEqual([s["time"] for s in data["slots"]], ["10:30"])
        self.assertIn(self.day.isoformat(), data["dates"])


class EditCancelRestoreTests(BookingFixture):
    """Изменение, удаление и отмена удаления записи клиентом (операция 5)."""

    def setUp(self):
        super().setUp()
        self.appt = make_appointment(self.client_a, self.slot10)
        self.client.force_login(self.client_a)

    def test_edit_changes_time_and_status(self):
        page = self.client.get(reverse("appointments:edit", args=[self.appt.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Удалить запись")
        # Текущее время записи есть в списке «Время»
        choices = [str(v) for v, _ in page.context["form"].fields["slot"].widget.choices]
        self.assertIn(str(self.slot10.pk), choices)
        response = self.client.post(
            reverse("appointments:edit", args=[self.appt.pk]), self.booking_data(self.slot1030, comment="Новый")
        )
        self.assertRedirects(response, reverse("appointments:my"))
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.slot, self.slot1030)
        self.assertEqual(self.appt.status, Appointment.Status.CHANGED)
        self.assertEqual(self.appt.comment, "Новый")
        self.assertTrue(services.is_free(self.slot10))

    def test_delete_and_undo(self):
        response = self.client.post(reverse("appointments:delete", args=[self.appt.pk]), follow=True)
        self.assertContains(response, "Запись удалена")
        restore_url = reverse("appointments:restore", args=[self.appt.pk])
        self.assertContains(response, f'action="{restore_url}"')
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)
        self.assertTrue(services.is_free(self.slot10))

        response = self.client.post(restore_url, follow=True)
        self.assertContains(response, "Запись восстановлена")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CREATED)
        self.assertEqual(
            list(AuditEvent.objects.filter(object=f"Appointment#{self.appt.pk}").values_list("action", flat=True)
                 .order_by("pk")),
            ["appointment.cancel", "appointment.restore"],
        )

    def test_restore_fails_if_slot_taken_meanwhile(self):
        self.client.post(reverse("appointments:delete", args=[self.appt.pk]))
        services.book(self.client_b, self.slot10.pk, self.service.pk)
        response = self.client.post(reverse("appointments:restore", args=[self.appt.pk]), follow=True)
        self.assertContains(response, "Не удалось восстановить запись")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)
        with self.assertRaises(services.BookingError):
            services.restore(self.appt, self.client_a)

    def test_restore_only_own_deleted_in_session(self):
        # Запись, отменённую врачом, клиент восстановить не может
        services.cancel(self.appt, self.doctor.user)
        response = self.client.post(reverse("appointments:restore", args=[self.appt.pk]), follow=True)
        self.assertContains(response, "Эту запись нельзя восстановить")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)

    def test_cancelled_appointment_cannot_be_edited(self):
        services.cancel(self.appt, self.client_a)
        response = self.client.get(reverse("appointments:edit", args=[self.appt.pk]))
        self.assertRedirects(response, reverse("appointments:my"))
        with self.assertRaises(services.BookingError):
            services.change(self.appt, self.slot1030.pk, self.service.pk)

    def test_paid_appointment_cannot_be_deleted_or_moved_by_client(self):
        Payment.objects.create(appointment=self.appt, amount=1500, status="paid", external_id="t-1")
        page = self.client.get(reverse("appointments:my"))
        self.assertContains(page, "Оплачена")
        self.assertNotContains(page, reverse("payments:pay", args=[self.appt.pk]))
        self.assertNotContains(page, reverse("appointments:delete", args=[self.appt.pk]))
        response = self.client.post(reverse("appointments:delete", args=[self.appt.pk]), follow=True)
        self.assertContains(response, "только администратор")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CREATED)
        with self.assertRaisesMessage(services.BookingError, "только администратор"):
            services.change(self.appt, self.slot1030.pk, self.service.pk, actor=self.client_a)
        # Администратор может перенести оплаченную запись
        services.change(self.appt, self.slot1030.pk, self.service.pk, actor=make_admin())

    def test_my_list_order(self):
        later = make_slot(self.doctor, day_after(3), "09:00")
        past = make_slot(self.doctor, day_after(-2), "09:00")
        a_later = make_appointment(self.client_a, later)
        a_past = make_appointment(self.client_a, past)
        cancelled = make_appointment(self.client_a, self.slot1030, status=Appointment.Status.CANCELLED)
        page = self.client.get(reverse("appointments:my"))
        self.assertEqual(page.context["tab"], "upcoming")
        self.assertEqual([a.pk for a in page.context["items"]], [self.appt.pk, a_later.pk])
        past_tab = self.client.get(reverse("appointments:my"), {"tab": "past"})
        self.assertEqual([a.pk for a in past_tab.context["items"]], [a_past.pk])
        cancelled_tab = self.client.get(reverse("appointments:my"), {"tab": "cancelled"})
        self.assertEqual([a.pk for a in cancelled_tab.context["items"]], [cancelled.pk])


class AccessControlTests(BookingFixture):
    """Доступ только к своим данным и разделам своей роли."""

    def setUp(self):
        super().setUp()
        self.appt = make_appointment(self.client_a, self.slot10)

    def test_client_cannot_touch_foreign_appointment(self):
        self.client.force_login(self.client_b)
        self.assertEqual(self.client.get(reverse("appointments:edit", args=[self.appt.pk])).status_code, 404)
        self.assertEqual(
            self.client.post(reverse("appointments:edit", args=[self.appt.pk]), self.booking_data(self.slot1030)).status_code,
            404,
        )
        self.assertEqual(self.client.post(reverse("appointments:delete", args=[self.appt.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("appointments:restore", args=[self.appt.pk])).status_code, 404)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.slot, self.slot10)
        self.assertEqual(self.appt.status, Appointment.Status.CREATED)
        page = self.client.get(reverse("appointments:my"))
        self.assertNotContains(page, reverse("appointments:edit", args=[self.appt.pk]))

    def test_guest_redirected_to_login(self):
        for name in ("appointments:my", "appointments:new", "appointments:doctor_list", "schedule:my_schedule"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 302, name)
            self.assertTrue(response["Location"].startswith(reverse("accounts:login")), name)

    def test_doctor_cannot_open_client_pages(self):
        self.client.force_login(self.doctor.user)
        self.assertEqual(self.client.get(reverse("appointments:my")).status_code, 403)
        self.assertEqual(self.client.get(reverse("appointments:new")).status_code, 403)
        self.assertEqual(self.client.get(reverse("appointments:edit", args=[self.appt.pk])).status_code, 403)

    def test_client_cannot_open_doctor_pages(self):
        self.client.force_login(self.client_a)
        self.assertEqual(self.client.get(reverse("appointments:doctor_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("schedule:my_schedule")).status_code, 403)
        self.assertEqual(self.client.post(reverse("appointments:doctor_cancel", args=[self.appt.pk])).status_code, 403)

    def test_state_changes_require_post(self):
        self.client.force_login(self.client_a)
        self.assertEqual(self.client.get(reverse("appointments:delete", args=[self.appt.pk])).status_code, 405)
        self.appt.refresh_from_db()
        self.assertTrue(self.appt.is_active)


class DoctorAppointmentsTests(BookingFixture):
    """«Врач: записи» (табл. 1.10, операция 9)."""

    def setUp(self):
        super().setUp()
        self.appt = make_appointment(self.client_a, self.slot10, comment="Температура")
        self.other_doctor = make_doctor("Сидоров", services=[self.service])
        self.foreign = make_appointment(self.client_b, make_slot(self.other_doctor, self.day, "10:00"))
        self.client.force_login(self.doctor.user)

    def test_list_shows_only_own_records(self):
        page = self.client.get(reverse("appointments:doctor_list"), {"date": self.day.isoformat()})
        self.assertEqual([a.pk for a in page.context["items"]], [self.appt.pk])
        self.assertContains(page, self.client_a.full_name)
        self.assertContains(page, self.client_a.phone_display)
        self.assertContains(page, "Температура")
        upcoming = self.client.get(reverse("appointments:doctor_list"), {"scope": "upcoming"})
        self.assertEqual([a.pk for a in upcoming.context["items"]], [self.appt.pk])
        filtered = self.client.get(reverse("appointments:doctor_list"), {"date": self.day.isoformat(), "status": "cancelled"})
        self.assertEqual(list(filtered.context["items"]), [])
        default = self.client.get(reverse("appointments:doctor_list"))
        self.assertEqual(default.status_code, 200)

    def test_reschedule_to_own_free_slot(self):
        page = self.client.get(reverse("appointments:doctor_edit", args=[self.appt.pk]))
        self.assertEqual(page.status_code, 200)
        response = self.client.post(
            reverse("appointments:doctor_edit", args=[self.appt.pk]),
            {"date": self.day.isoformat(), "slot": self.slot1030.pk, "save": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.slot, self.slot1030)
        self.assertEqual(self.appt.status, Appointment.Status.CHANGED)

    def test_cannot_reschedule_to_foreign_slot(self):
        foreign_free = make_slot(self.other_doctor, self.day, "11:00")
        response = self.client.post(
            reverse("appointments:doctor_edit", args=[self.appt.pk]),
            {"date": self.day.isoformat(), "slot": foreign_free.pk, "save": "1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("slot", response.context["form"].errors)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.slot, self.slot10)

    def test_cancel_own_and_not_foreign(self):
        response = self.client.post(reverse("appointments:doctor_cancel", args=[self.appt.pk]), follow=True)
        self.assertContains(response, "отменена")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)
        self.assertTrue(services.is_free(self.slot10))
        self.assertEqual(self.client.post(reverse("appointments:doctor_cancel", args=[self.foreign.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("appointments:doctor_edit", args=[self.foreign.pk])).status_code, 404)
        self.foreign.refresh_from_db()
        self.assertTrue(self.foreign.is_active)
