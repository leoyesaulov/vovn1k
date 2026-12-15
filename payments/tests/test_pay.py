"""
Тесты оплаты: тест-кейс TC-06 (ЛР №4), защита от двойной оплаты,
доступ только к своей записи, ошибки шлюза, срок карты ММ/ГГ и ММ/ГГГГ (ЛР №6).
"""
from datetime import date
from decimal import Decimal

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from appointments.models import Appointment
from audit.models import AuditEvent
from payments import services
from payments.models import Payment

from .factories import (
    DECLINED_CARD, UNAVAILABLE_CARD, card_data, future_expiry, make_appointment, make_doctor, make_user, reset_stub,
)


class PaymentPageTests(TestCase):
    def setUp(self):
        reset_stub()
        self.client_user = make_user("client@clinic.test", phone="+79001112233")
        self.doctor, self.service = make_doctor()
        self.appt = make_appointment(self.client_user, self.doctor, self.service)
        self.url = reverse("payments:pay", args=[self.appt.pk])
        self.client.force_login(self.client_user)

    def post(self, **kwargs):
        return self.client.post(self.url, card_data(**kwargs))

    # --- TC-06 -------------------------------------------------------------
    def test_tc06_page_defaults(self):
        """Шаг 2: открыта «Оплата», выбрано «Услуга», сумма — целое число в рублях, форма с data-guard."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "payments/pay.html")
        html = response.content.decode().replace("\xa0", " ")
        self.assertRegex(html, r'value="service" data-amount="2 500 ₽"\s+checked')
        self.assertNotRegex(html, r'value="visit"[^>]*checked')
        self.assertIn("2 500 ₽", html)
        self.assertNotIn("2 500,00", html)
        self.assertIn("data-guard", html)
        self.assertIn('data-mask="card"', html)
        self.assertIn('type="password"', html)  # CVC скрыт
        self.assertIn("ММ/ГГ", html)  # подсказка формата срока (ЛР №6)

    def test_tc06_expired_card_rejected(self):
        """Шаг 4: срок 01/20 — ошибка «срок карты истёк», оплата не выполняется."""
        response = self.post(expiry="01/20")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Срок действия карты истёк")
        self.assertContains(response, "ММ/ГГ")
        self.assertFalse(Payment.objects.exists())

    def test_tc06_successful_payment(self):
        """Шаги 5–6: корректные данные — запись «Оплачена», переход в «Мои записи»."""
        response = self.post()
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(payment.kind, Payment.Kind.SERVICE)
        self.assertEqual(payment.amount, Decimal("2500.00"))
        self.assertEqual(payment.card_last4, "1111")
        self.assertTrue(Appointment.objects.get(pk=self.appt.pk).is_paid)
        texts = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertTrue(any("Оплата выполнена" in t and "Оплачена" in t for t in texts))
        self.assertTrue(AuditEvent.objects.filter(action="payment.paid", user=self.client_user).exists())

    def test_tc06_second_payment_rejected(self):
        """ФТ-5: повторная оплата оплаченной услуги невозможна, второй платёж не создаётся."""
        self.post()
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Услуга уже оплачена")
        self.assertEqual(Payment.objects.count(), 1)
        with self.assertRaisesMessage(services.PaymentError, "Услуга уже оплачена"):
            services.pay(self.appt, "service", _card(), actor=self.client_user)
        self.assertEqual(Payment.objects.count(), 1)

    def test_fully_paid_appointment_redirects(self):
        self.post(kind="service")
        self.post(kind="visit")
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)
        self.assertEqual(Payment.objects.filter(status="paid").count(), 2)

    # --- Идемпотентность --------------------------------------------------
    def test_double_click_creates_one_payment(self):
        """Повторная отправка формы с тем же идентификатором операции не создаёт второй платёж."""
        data = card_data()
        first = self.client.post(self.url, data)
        second = self.client.post(self.url, data)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="payment.paid").count(), 1)

    def test_service_idempotent_by_operation_id(self):
        op = "b" * 32
        p1 = services.pay(self.appt, "service", _card(), actor=self.client_user, operation_id=op)
        p2 = services.pay(self.appt, "service", _card(), actor=self.client_user, operation_id=op)
        self.assertEqual(p1.pk, p2.pk)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(p1.external_id, f"ml-{self.appt.pk}-service-{op}")

    # --- Проверка данных карты -------------------------------------------
    def test_invalid_card_number_rejected(self):
        for number, message in [
            ("4111 1111 1111 111", "16 цифр"),  # 15 цифр — граница из РПЗ
            ("4111 1111 1111 1112", "Неверный номер карты"),  # не проходит проверку Луна
            ("abcd", "16 цифр"),
        ]:
            response = self.post(number=number)
            self.assertContains(response, message, msg_prefix=number)
        self.assertFalse(Payment.objects.exists())

    def test_invalid_cvc_rejected(self):
        response = self.post(cvc="12")
        self.assertContains(response, "CVC — 3 цифры")
        self.assertFalse(Payment.objects.exists())

    def test_expiry_four_digit_year_accepted(self):
        """Доработка по ЛР №6: срок в формате ММ/ГГГГ принимается и приводится к ММ/ГГ."""
        response = self.post(expiry=future_expiry(four_digit_year=True))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Payment.objects.get().status, Payment.Status.PAID)

    def test_bad_month_shows_expected_format(self):
        response = self.post(expiry="13/30")
        self.assertContains(response, "Месяц должен быть от 01 до 12")
        self.assertContains(response, "Формат ММ/ГГ, например 12/30")

    # --- Ошибки шлюза -----------------------------------------------------
    def test_declined_card_keeps_unpaid(self):
        """При отказе банка статус не меняется, деньги не списываются, можно повторить."""
        response = self.post(number=DECLINED_CARD)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Карта отклонена банком")
        self.assertContains(response, "деньги не списаны")
        self.assertFalse(Appointment.objects.get(pk=self.appt.pk).is_paid)
        self.assertEqual(Payment.objects.get().status, Payment.Status.ERROR)
        self.assertTrue(AuditEvent.objects.filter(action="payment.error").exists())
        # Повторная попытка с другой картой проходит
        self.assertEqual(self.post().status_code, 302)
        self.assertTrue(Appointment.objects.get(pk=self.appt.pk).is_paid)

    def test_gateway_unavailable(self):
        response = self.post(number=UNAVAILABLE_CARD)
        self.assertContains(response, "временно недоступен")
        self.assertFalse(Payment.objects.filter(status="paid").exists())

    def test_card_data_not_stored(self):
        """Данные карты не сохраняются в БД клиники: только последние 4 цифры."""
        self.post(number="5555 5555 5555 4444")
        payment = Payment.objects.get()
        self.assertEqual(payment.card_last4, "4444")
        stored = " ".join(str(v) for v in Payment.objects.values().get().values())
        stored += " ".join(e.object for e in AuditEvent.objects.all())
        self.assertNotIn("5555555555554444", stored)
        self.assertNotIn("555555555555", stored)

    # --- Вид оплаты «Приём» ----------------------------------------------
    def test_visit_payment_uses_visit_price(self):
        response = self.post(kind="visit")
        self.assertEqual(response.status_code, 302)
        payment = Payment.objects.get()
        self.assertEqual(payment.kind, Payment.Kind.VISIT)
        self.assertEqual(payment.amount, services.VISIT_PRICE)
        # Услуга при этом остаётся неоплаченной (is_paid теперь означает «оплачен любой вид»)
        appt = Appointment.objects.get(pk=self.appt.pk)
        self.assertFalse(appt.is_service_paid)
        self.assertTrue(appt.is_paid)
        self.assertEqual(services.paid_kinds(self.appt), {Payment.Kind.VISIT})
        page = self.client.get(self.url)
        self.assertContains(page, "Приём — оплачено")

    # --- Доступ -------------------------------------------------------------
    def test_foreign_appointment_404(self):
        other = make_user("other@clinic.test", last_name="Сидоров")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.post().status_code, 404)
        self.assertFalse(Payment.objects.exists())

    def test_missing_appointment_404(self):
        self.assertEqual(self.client.get(reverse("payments:pay", args=[999999])).status_code, 404)

    def test_guest_redirected_to_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_other_roles_forbidden(self):
        admin = make_user("admin@clinic.test", role="admin", last_name="Админов")
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.doctor.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_cancelled_appointment_cannot_be_paid(self):
        Appointment.objects.filter(pk=self.appt.pk).update(status=Appointment.Status.CANCELLED)
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)
        self.assertEqual(self.post().status_code, 302)
        self.assertFalse(Payment.objects.exists())
        self.appt.refresh_from_db()
        with self.assertRaisesMessage(services.PaymentError, "Отменённую запись"):
            services.pay(self.appt, "service", _card(), actor=self.client_user)


def _card(number="4111111111111111"):
    from payments.gateway import Card

    return Card(number=number, exp_month=12, exp_year=date.today().year + 3, cvc="123")
