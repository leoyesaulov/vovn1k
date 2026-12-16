"""
Оплата через СБП (Система быстрых платежей) и вёрстка страницы «Оплата» по макету p09.

При оплате через СБП поля карты не обязательны и игнорируются; заглушка шлюза
проводит оплату, клиент тестового контура банка СБП не поддерживает — клиент
видит понятную ошибку, платёж не создаётся, деньги не списаны.
"""
import re
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditEvent
from payments import gateway as gateway_module
from payments import services
from payments.admin import PaymentAdmin
from payments.forms import PaymentForm
from payments.gateway import BankGateway, StubGateway
from payments.gateway.bank import SBP_UNSUPPORTED_MESSAGE
from payments.models import Payment

from .factories import card_data, make_appointment, make_doctor, make_user, reset_stub

BANK = {"PAYMENT_MODE": "bank", "PAYMENT_BANK_URL": "https://bank.example/api", "PAYMENT_BANK_TOKEN": "t"}


def sbp_data(kind="service", **extra):
    """Данные формы при оплате через СБП: только вид, способ и идентификатор операции."""
    data = card_data(kind=kind, method="sbp", **extra)
    for name in ("card_number", "expiry", "cvc"):
        data.pop(name)
    return data


class Base(TestCase):
    def setUp(self):
        reset_stub()
        self.client_user = make_user("client@clinic.test", phone="+79001112233")
        self.doctor, self.service = make_doctor()
        self.appt = make_appointment(self.client_user, self.doctor, self.service)
        self.url = reverse("payments:pay", args=[self.appt.pk])
        self.client.force_login(self.client_user)


class SbpPaymentTests(Base):
    def test_sbp_stub_success_without_card_fields(self):
        stub = gateway_module._stub
        with mock.patch.object(stub, "charge", wraps=stub.charge) as charge, \
                mock.patch.object(stub, "charge_sbp", wraps=stub.charge_sbp) as charge_sbp:
            response = self.client.post(self.url, sbp_data())
        self.assertRedirects(response, reverse("appointments:my"), fetch_redirect_response=False)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(payment.method, Payment.Method.SBP)
        self.assertEqual(payment.card_last4, "")
        self.assertEqual(payment.amount, Decimal("2500.00"))
        charge.assert_not_called()
        charge_sbp.assert_called_once()
        self.assertEqual(charge_sbp.call_args.kwargs["idempotency_key"], payment.external_id)
        # Способ оплаты записан в журнал
        event = AuditEvent.objects.get(action="payment.paid")
        self.assertEqual(event.object, f"Payment#{payment.pk} service 2500.00 sbp")

    def test_sbp_ignores_invalid_card_fields(self):
        """Поля карты при оплате через СБП не проверяются и не передаются шлюзу."""
        data = card_data(method="sbp", number="1234", expiry="01/20", cvc="1")
        form = PaymentForm(data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.card())
        self.assertEqual(form.cleaned_data["card_number"], "")
        self.assertEqual(form.cleaned_data["cvc"], "")
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Payment.objects.get().card_last4, "")

    def test_sbp_double_submit_creates_one_payment(self):
        data = sbp_data()
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="payment.paid").count(), 1)

    def test_sbp_visit_after_card_service(self):
        self.client.post(self.url, card_data(kind="service"))
        self.assertEqual(self.client.post(self.url, sbp_data(kind="visit")).status_code, 302)
        methods = dict(Payment.objects.values_list("kind", "method"))
        self.assertEqual(methods, {"service": "card", "visit": "sbp"})

    @override_settings(**BANK)
    def test_sbp_with_bank_gateway_friendly_error(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            response = self.client.post(self.url, sbp_data())
        urlopen.assert_not_called()  # запрос в банк не отправлялся
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "СБП не поддерживается платёжным шлюзом банка")
        self.assertContains(response, "деньги не списаны")
        self.assertFalse(Payment.objects.exists())
        self.assertFalse(self.appt.payments.filter(status="paid").exists())
        # Новый идентификатор операции: прежняя операция не начиналась
        self.assertNotEqual(
            re.search(r'name="operation_id" value="([0-9a-f]{32})"', response.content.decode()).group(1),
            sbp_data()["operation_id"],
        )

    def test_bank_charge_sbp_is_definite_decline(self):
        result = BankGateway(base_url="https://bank.example/api", token="t").charge_sbp(
            Decimal("100"), "test", idempotency_key="k"
        )
        self.assertFalse(result.ok)
        self.assertFalse(result.uncertain)
        self.assertEqual(result.error, SBP_UNSUPPORTED_MESSAGE)
        self.assertFalse(BankGateway.supports_sbp)
        self.assertTrue(StubGateway.supports_sbp)

    def test_gateway_decline_for_sbp_marks_error_not_unknown(self):
        """Если шлюз всё же принял запрос СБП и отказал, платёж «Ошибка», деньги не списаны."""
        gw = mock.Mock(supports_sbp=True)
        gw.charge_sbp.return_value = BankGateway.charge_sbp(None, Decimal("1"), "", "k")
        with mock.patch("payments.services.get_gateway", return_value=gw):
            with self.assertRaisesMessage(services.PaymentError, "деньги не списаны"):
                services.pay(self.appt, "service", None, actor=self.client_user, method="sbp")
        gw.charge.assert_not_called()
        self.assertEqual(Payment.objects.get().status, Payment.Status.ERROR)

    def test_retry_with_other_method_is_blocked(self):
        """Повтор операции с неизвестным результатом возможен только тем же способом."""
        op = "c" * 32
        Payment.objects.create(
            appointment=self.appt, kind="service", amount=Decimal("2500.00"), status=Payment.Status.UNKNOWN,
            external_id=services.operation_key(self.appt, "service", op), card_last4="0127",
        )
        with self.assertRaises(services.PaymentError) as ctx:
            services.pay(self.appt, "service", None, actor=self.client_user, operation_id=op, method="sbp")
        self.assertTrue(ctx.exception.retry_same_key)
        self.assertIn("Банковская карта", str(ctx.exception))
        self.assertEqual(Payment.objects.get().status, Payment.Status.UNKNOWN)

    def test_card_flow_unchanged(self):
        """Без поля method оплачивается картой: проверки карты и последние 4 цифры как раньше."""
        response = self.client.post(self.url, card_data(cvc="12"))
        self.assertContains(response, "CVC — 3 цифры")
        response = self.client.post(self.url, card_data())
        self.assertEqual(response.status_code, 302)
        payment = Payment.objects.get()
        self.assertEqual(payment.method, Payment.Method.CARD)
        self.assertEqual(payment.card_last4, "1111")
        with self.assertRaisesMessage(services.PaymentError, "Введите данные банковской карты"):
            services.pay(self.appt, "visit", None, actor=self.client_user)

    def test_mark_paid_unaffected(self):
        admin = make_user("admin@clinic.test", role="admin", last_name="Админов")
        payment = services.mark_paid(self.appt, "service", actor=admin)
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(AuditEvent.objects.get(action="payment.mark_paid").object.split()[-1], "cash")
        self.assertEqual(PaymentAdmin.method_display(None, payment), "В кассе")
        self.assertIn("method_display", PaymentAdmin.list_display)


class PayPageLayoutTests(Base):
    def html(self):
        return self.client.get(self.url).content.decode().replace("\xa0", " ")

    def test_page_renders_method_radios_and_qr_block(self):
        html = self.html()
        self.assertRegex(html, r'<input type="radio" name="method" value="card"[^>]*checked')
        self.assertRegex(html, r'<input type="radio" name="method" value="sbp"')
        self.assertIn("Способ оплаты", html)
        self.assertIn("Банковская карта", html)
        self.assertIn("СБП", html)
        self.assertIn("data-pay-card", html)
        self.assertIn("data-pay-sbp", html)
        self.assertIn('class="pay-qr"', html)
        self.assertIn(
            "Отсканируйте QR-код в приложении банка и подтвердите оплату. После подтверждения нажмите «Оплатить».",
            html,
        )
        # Без JS видны оба блока: сервер не скрывает ни один
        self.assertNotRegex(html, r"data-pay-(card|sbp)[^>]*hidden")
        self.assertNotRegex(html, r"<img[^>]+qr", "QR-код — встроенный SVG, без внешних изображений")

    def test_mockup_texts_and_structure(self):
        html = self.html()
        self.assertIn(f'<h1 class="page-title">Оплата записи №{self.appt.pk}</h1>', html)
        self.assertNotIn("page-subtitle", html)
        for text in (
            "Услуга", "Приём", "Номер карты", "0000 0000 0000 0000", "Срок действия", "ММ / ГГ", "CVC",
            "Держатель карты", "Данные карты передаются платёжному шлюзу и не сохраняются",
            "Вернуться к моим записям", "Ваша запись", "Врач", "Дата и время", "Статус оплаты", "К оплате",
        ):
            self.assertIn(text, html, text)
        self.assertIn("data-password", html)  # значок «глаз» у CVC
        self.assertIn('class="big-sum" data-sum', html)
        self.assertIn("Не оплачена", html)
        self.assertIn(self.doctor.user.short_name, html)

    def test_exactly_one_accent_button(self):
        html = self.html()
        self.assertEqual(len(re.findall(r'class="[^"]*\bbtn--accent\b', html)), 1)
        self.assertRegex(html, r'btn--accent[^>]*>\s*Оплатить <span data-sum>2 500 ₽</span>')
