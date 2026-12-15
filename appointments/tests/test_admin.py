"""
Тесты раздела «Администратор: записи и оплаты» (ЛР №3, табл. 1.11; операция 10;
TC-06, шаг 7 и постусловие: оплаченную запись удалить нельзя, после возврата — можно).
"""
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from appointments.models import Appointment
from audit.models import AuditEvent
from payments import services as payment_services
from payments.models import Payment
from payments.tests.factories import card_data, make_appointment, make_doctor, make_slot, make_user, reset_stub


class AdminSectionTests(TestCase):
    def setUp(self):
        reset_stub()
        self.admin = make_user("admin@clinic.test", role="admin", last_name="Админова", first_name="Ольга")
        self.patient = make_user("client@clinic.test", last_name="Петров", phone="+79001112233")
        self.other = make_user("other@clinic.test", last_name="Сидоров", phone="+79004445566")
        self.doctor, self.service = make_doctor()
        self.doctor2, self.service2 = make_doctor(last_name="Смирнов", price="3000.00")
        self.appt = make_appointment(self.patient, self.doctor, self.service)
        self.appt2 = make_appointment(self.other, self.doctor2, self.service2, slot=make_slot(self.doctor2, days=5))
        self.list_url = reverse("appointments:admin_list")
        self.client.force_login(self.admin)

    def messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    # --- Доступ ---------------------------------------------------------------
    def test_admin_pages_require_admin_role(self):
        urls_get = [
            self.list_url,
            reverse("payments:admin_appointment_new"),
            reverse("payments:admin_appointment_edit", args=[self.appt.pk]),
        ]
        urls_post = [
            reverse("payments:admin_appointment_cancel", args=[self.appt.pk]),
            reverse("payments:admin_appointment_restore", args=[self.appt.pk]),
            reverse("payments:admin_mark_paid", args=[self.appt.pk]),
        ]
        for user in (self.patient, self.doctor.user):
            self.client.force_login(user)
            for url in urls_get:
                self.assertEqual(self.client.get(url).status_code, 403, url)
            for url in urls_post:
                self.assertEqual(self.client.post(url, {"kind": "service"}).status_code, 403, url)
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(Appointment.objects.get(pk=self.appt.pk).status, Appointment.Status.CREATED)
        self.client.logout()
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_refund_requires_admin(self):
        payment = payment_services.mark_paid(self.appt, "service", actor=self.admin)
        self.client.force_login(self.patient)
        self.assertEqual(self.client.post(reverse("payments:admin_refund", args=[payment.pk])).status_code, 403)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)

    # --- Таблица и фильтры ----------------------------------------------------
    def test_list_shows_appointments(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "appointments/admin/list.html")
        html = response.content.decode().replace("\xa0", " ")
        self.assertIn("Петров Пётр Иванович", html)
        self.assertIn("+7 (900) 111-22-33", html)
        self.assertIn("2 500 ₽", html)
        self.assertIn("Создана", html)
        self.assertIn("Не оплачена", html)
        self.assertIn("Добавить запись", html)
        self.assertIn("Отметить оплаченной: услуга", html)

    def test_filters(self):
        payment_services.mark_paid(self.appt, "service", actor=self.admin)
        cases = [
            ({"q": "петров"}, [self.appt]),
            ({"q": "Сидоров"}, [self.appt2]),
            ({"doctor": self.doctor2.pk}, [self.appt2]),
            ({"payment": "paid"}, [self.appt]),
            ({"payment": "unpaid"}, [self.appt2]),
            ({"status": "cancelled"}, []),
            ({"date_from": self.appt2.slot.start_at.date().isoformat()}, [self.appt2]),
            ({"date_to": self.appt.slot.start_at.date().isoformat()}, [self.appt]),
        ]
        for params, expected in cases:
            response = self.client.get(self.list_url, params)
            got = [row["appointment"].pk for row in response.context["rows"]]
            self.assertEqual(got, [a.pk for a in expected], params)

    def test_pagination(self):
        for i in range(25):
            make_appointment(self.patient, self.doctor, self.service, slot=make_slot(self.doctor, days=10, hour=8 + i // 2, minute=30 * (i % 2)))
        response = self.client.get(self.list_url)
        self.assertEqual(len(response.context["rows"]), 20)
        self.assertContains(response, "Страница 1 из 2")
        response = self.client.get(self.list_url, {"page": 2, "q": "Петров"})
        self.assertEqual(len(response.context["rows"]), 6)

    # --- Добавление и изменение записи ---------------------------------------
    def test_admin_creates_appointment_for_client(self):
        slot = make_slot(self.doctor, days=3, hour=11)
        url = reverse("payments:admin_appointment_new")
        # Выбор врача перезагружает форму со свободным временем и услугами врача
        reload = self.client.post(url, {"client": self.other.pk, "doctor": self.doctor.pk, "reload": "1"})
        self.assertEqual(reload.status_code, 200)
        offered = [pk for _, group in reload.context["form"].fields["slot"].choices[1:] for pk, _ in group]
        self.assertIn(slot.pk, offered)
        self.assertNotIn(self.appt.slot_id, offered)  # занятое время не предлагается
        response = self.client.post(url, {
            "client": self.other.pk, "doctor": self.doctor.pk, "slot": slot.pk,
            "service": self.service.pk, "comment": "Запись по телефону",
        })
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        appt = Appointment.objects.get(slot=slot)
        self.assertEqual(appt.client, self.other)
        self.assertEqual(appt.status, Appointment.Status.CREATED)
        self.assertEqual(appt.price, self.service.price)
        self.assertTrue(AuditEvent.objects.filter(action="appointment.create", user=self.admin).exists())

    def test_admin_create_busy_slot_rejected(self):
        response = self.client.post(reverse("payments:admin_appointment_new"), {
            "client": self.other.pk, "doctor": self.doctor.pk, "slot": self.appt.slot_id, "service": self.service.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "выберите другое свободное время")
        self.assertEqual(Appointment.objects.filter(slot=self.appt.slot).count(), 1)

    def test_admin_create_form_renders(self):
        response = self.client.get(reverse("payments:admin_appointment_new"), {"doctor": self.doctor.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Выберите пациента")
        self.assertContains(response, "Консультация терапевта (Иванова)")

    def test_admin_edits_paid_appointment(self):
        payment_services.mark_paid(self.appt, "service", actor=self.admin)
        new_slot = make_slot(self.doctor, days=4, hour=12)
        url = reverse("payments:admin_appointment_edit", args=[self.appt.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "текущее время записи")
        response = self.client.post(url, {
            "doctor": self.doctor.pk, "slot": new_slot.pk, "service": self.service.pk, "comment": "Перенос",
        })
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.slot, new_slot)
        self.assertEqual(self.appt.status, Appointment.Status.CHANGED)
        self.assertTrue(AuditEvent.objects.filter(action="appointment.change", user=self.admin).exists())

    # --- Удаление ------------------------------------------------------------
    def test_cancel_and_restore(self):
        url = reverse("payments:admin_appointment_cancel", args=[self.appt.pk])
        response = self.client.post(url, {"next": self.list_url + "?q=Петров"})
        self.assertRedirects(response, self.list_url + "?q=Петров", fetch_redirect_response=False)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)
        message = list(get_messages(response.wsgi_request))[0]
        self.assertIn("undo:" + reverse("payments:admin_appointment_restore", args=[self.appt.pk]), message.extra_tags)
        self.client.post(reverse("payments:admin_appointment_restore", args=[self.appt.pk]))
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CHANGED)

    def test_cancel_unsafe_next_ignored(self):
        url = reverse("payments:admin_appointment_cancel", args=[self.appt.pk])
        response = self.client.post(url, {"next": "https://evil.example/"})
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)

    # --- Оплата: TC-06 (шаг 7 и постусловие) ----------------------------------
    def test_tc06_paid_appointment_in_admin_list_then_refund_and_delete(self):
        self.client.force_login(self.patient)
        self.client.post(reverse("payments:pay", args=[self.appt.pk]), card_data())
        self.client.force_login(self.admin)
        response = self.client.get(self.list_url)
        row = next(r for r in response.context["rows"] if r["appointment"].pk == self.appt.pk)
        self.assertEqual(row["payment_state"], "paid")
        self.assertFalse(row["can_cancel"])  # значок «Удалить» недоступен
        self.assertContains(response, "Оплаченную запись удалить нельзя")
        # Попытка удалить в обход интерфейса отклоняется
        self.client.post(reverse("payments:admin_appointment_cancel", args=[self.appt.pk]))
        self.assertEqual(Appointment.objects.get(pk=self.appt.pk).status, Appointment.Status.CREATED)
        # Возврат (значок «Оплата» → «Оформить возврат»), затем удаление
        payment = Payment.objects.get(appointment=self.appt, status="paid")
        response = self.client.post(reverse("payments:admin_refund", args=[payment.pk]))
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertTrue(AuditEvent.objects.filter(action="payment.refund", user=self.admin).exists())
        self.client.post(reverse("payments:admin_appointment_cancel", args=[self.appt.pk]))
        self.assertEqual(Appointment.objects.get(pk=self.appt.pk).status, Appointment.Status.CANCELLED)
        response = self.client.get(self.list_url, {"payment": "refunded"})
        self.assertEqual([r["appointment"].pk for r in response.context["rows"]], [self.appt.pk])

    def test_mark_paid_flow(self):
        url = reverse("payments:admin_mark_paid", args=[self.appt.pk])
        response = self.client.post(url, {"kind": "service"})
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(payment.amount, self.service.price)
        self.assertTrue(payment.external_id.startswith("cash-"))
        self.assertTrue(Appointment.objects.get(pk=self.appt.pk).is_paid)
        self.assertTrue(AuditEvent.objects.filter(action="payment.mark_paid", user=self.admin).exists())
        # Повторная отметка не создаёт второй платёж
        response = self.client.post(url, {"kind": "service"})
        self.assertIn("Услуга уже оплачена", " ".join(self.messages(response)))
        self.assertEqual(Payment.objects.count(), 1)
        # Возврат наличной оплаты и повторный возврат
        refund_url = reverse("payments:admin_refund", args=[payment.pk])
        self.client.post(refund_url)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        response = self.client.post(refund_url)
        self.assertIn("только для оплаченного", " ".join(self.messages(response)))
        # После возврата запись снова можно отметить оплаченной
        self.client.post(url, {"kind": "service"})
        self.assertEqual(Payment.objects.filter(status="paid").count(), 1)

    def test_mark_paid_cancelled_rejected(self):
        Appointment.objects.filter(pk=self.appt.pk).update(status=Appointment.Status.CANCELLED)
        response = self.client.post(reverse("payments:admin_mark_paid", args=[self.appt.pk]), {"kind": "visit"})
        self.assertIn("Отменённую запись", " ".join(self.messages(response)))
        self.assertFalse(Payment.objects.exists())

    def test_mark_paid_requires_post(self):
        self.assertEqual(self.client.get(reverse("payments:admin_mark_paid", args=[self.appt.pk])).status_code, 405)
