"""
Надёжность оплаты: неопределённый ответ банка, повтор с тем же ключом,
сохранность записи о платеже при любом сбое шлюза, возврат по идентификатору
банка, проверка платежей «Требует проверки» администратором, защита данных карты.
"""
import json
import re
import urllib.error
from datetime import date
from decimal import Decimal
from http.client import IncompleteRead
from unittest import mock

from django.contrib.messages import get_messages
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from audit.models import AuditEvent
from core.templatetags.ui import badge, rub
from payments import gateway as gateway_module
from payments import services
from payments.gateway import Card, GatewayResult
from payments.models import Payment

from .factories import (
    DECLINED_CARD, GOOD_CARD, UNCERTAIN_CARD, card_data, make_appointment, make_doctor, make_user, reset_stub,
)

BANK = {"PAYMENT_MODE": "bank", "PAYMENT_BANK_URL": "https://bank.example/api", "PAYMENT_BANK_TOKEN": "t"}


def _competing_paid(appt):
    return Payment.objects.create(
        appointment=appt, kind="service", amount=Decimal("2500.00"), status=Payment.Status.PAID,
        external_id="cash-competing",
    )


def _card(number="4111111111111111"):
    return Card(number=number, exp_month=12, exp_year=date.today().year + 3, cvc="123")


class _Body:
    """Ответ urlopen с произвольным телом или ошибкой чтения."""

    status = 200

    def __init__(self, body=b"", error=None):
        self.body, self.error = body, error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        if self.error:
            raise self.error
        return self.body


def _operation_id(response):
    match = re.search(r'name="operation_id" value="([0-9a-f]{32})"', response.content.decode())
    return match.group(1) if match else None


class Base(TestCase):
    def setUp(self):
        reset_stub()
        self.client_user = make_user("client@clinic.test", phone="+79001112233")
        self.admin = make_user("admin@clinic.test", role="admin", last_name="Админов")
        self.doctor, self.service = make_doctor()
        self.appt = make_appointment(self.client_user, self.doctor, self.service)
        self.url = reverse("payments:pay", args=[self.appt.pk])
        self.client.force_login(self.client_user)

    def unknown_payment(self, kind="service", **extra):
        return Payment.objects.create(
            appointment=self.appt, kind=kind, amount=Decimal("2500.00"), status=Payment.Status.UNKNOWN,
            external_id=f"ml-{self.appt.pk}-{kind}-{'a' * 32}", card_last4="0127", **extra,
        )


class UncertainChargeTests(Base):
    def test_uncertain_charge_keeps_row_unknown_and_same_key_retry_charges_once(self):
        stub = gateway_module._stub
        with mock.patch.object(stub, "charge", wraps=stub.charge) as charge:
            data = card_data(number=UNCERTAIN_CARD)
            response = self.client.post(self.url, data)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Банк не подтвердил результат оплаты")
            self.assertNotContains(response, "деньги не списаны")
            payment = Payment.objects.get()
            self.assertEqual(payment.status, Payment.Status.UNKNOWN)
            self.assertTrue(AuditEvent.objects.filter(action="payment.unknown").exists())
            # Статус оплаты на странице берётся свежим запросом, а не из платежей, загруженных до оплаты
            self.assertTrue(response.context["awaiting_check"])
            # Идентификатор операции сохранён в форме, номер карты и CVC — нет
            self.assertEqual(_operation_id(response), data["operation_id"])
            self.assertNotContains(response, "0000 0000 0127")
            self.assertNotContains(response, 'value="123"')

            # Повтор с тем же идентификатором: тот же платёж, банк возвращает результат первой операции
            response = self.client.post(self.url, card_data(number=GOOD_CARD, operation_id=data["operation_id"]))
            self.assertEqual(response.status_code, 302)
        self.assertEqual(Payment.objects.count(), 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        keys = {c.kwargs["idempotency_key"] for c in charge.call_args_list}
        self.assertEqual(keys, {payment.external_id})
        self.assertEqual(charge.call_count, 2)

    def test_new_key_blocked_while_unknown(self):
        self.unknown_payment()
        response = self.client.post(self.url, card_data())
        self.assertContains(response, "ожидает проверки")
        self.assertEqual(Payment.objects.count(), 1)
        # Оплата в кассе того же вида тоже заблокирована до проверки
        with self.assertRaisesMessage(services.PaymentError, "ожидает проверки"):
            services.mark_paid(self.appt, "service", actor=self.admin)
        # Другой вид оплаты не заблокирован
        self.assertEqual(self.client.post(self.url, card_data(kind="visit")).status_code, 302)

    def test_pay_page_shows_awaiting_check(self):
        self.unknown_payment()
        response = self.client.get(self.url)
        self.assertContains(response, "Требует проверки")
        self.assertContains(response, "Не оплачивайте повторно")

    def test_gateway_exception_keeps_row(self):
        """Любое исключение адаптера: платёж остаётся в БД со статусом «Требует проверки»."""
        broken = mock.Mock()
        broken.charge.side_effect = IncompleteRead(b"partial")
        with mock.patch("payments.services.get_gateway", return_value=broken):
            with self.assertRaises(services.PaymentError) as ctx:
                services.pay(self.appt, "service", _card(), actor=self.client_user, operation_id="b" * 32)
        self.assertTrue(ctx.exception.retry_same_key)
        self.assertEqual(Payment.objects.get().status, Payment.Status.UNKNOWN)

    @override_settings(**BANK)
    def test_malformed_bank_response_keeps_row(self):
        for i, reply in enumerate([_Body(b"[1, 2, 3]"), _Body(error=IncompleteRead(b'{"status"'))]):
            with self.subTest(reply=i):
                with mock.patch("urllib.request.urlopen", return_value=reply):
                    with self.assertRaises(services.PaymentError) as ctx:
                        services.pay(self.appt, "service", _card(), actor=self.client_user, operation_id=f"{i}" * 32)
                self.assertTrue(ctx.exception.retry_same_key)
                self.assertEqual(Payment.objects.get(external_id__endswith=f"{i}" * 32).status, "unknown")
                Payment.objects.all().update(status=Payment.Status.ERROR)  # следующий подтест — новая операция

    @override_settings(**BANK)
    def test_connection_refused_is_error_and_new_key(self):
        error = urllib.error.URLError(ConnectionRefusedError(61, "refused"))
        data = card_data()
        with mock.patch("urllib.request.urlopen", side_effect=error):
            response = self.client.post(self.url, data)
        self.assertContains(response, "деньги не списаны")
        self.assertEqual(Payment.objects.get().status, Payment.Status.ERROR)
        new_id = _operation_id(response)
        self.assertIsNotNone(new_id)
        self.assertNotEqual(new_id, data["operation_id"])

    @override_settings(**BANK)
    def test_success_stores_bank_id(self):
        body = json.dumps({"status": "succeeded", "id": "bank-42"}).encode()
        with mock.patch("urllib.request.urlopen", return_value=_Body(body)):
            payment = services.pay(self.appt, "service", _card(), actor=self.client_user)
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(Payment.objects.get().gateway_id, "bank-42")

    def test_declined_card_issues_new_key_and_hides_card(self):
        data = card_data(number=DECLINED_CARD)
        response = self.client.post(self.url, data)
        self.assertContains(response, "деньги не списаны")
        self.assertNotEqual(_operation_id(response), data["operation_id"])
        self.assertNotContains(response, "0000 0000 0002")
        # Поля карты пусты, но ошибок «обязательное поле» у них нет — только общая ошибка
        self.assertEqual(list(response.context["form"].errors), ["__all__"])

    def test_paid_race_refunds_with_gateway_id(self):
        """Параллельная оплата того же вида успела раньше: деньги этой операции возвращаются по id банка."""
        gw = mock.Mock()

        def charge(amount, card, description, idempotency_key):
            # Конкурирующая оплата того же вида (mark_paid теперь заблокирован незавершённой
            # операцией, поэтому гонка имитируется прямой вставкой оплаченного платежа)
            _competing_paid(self.appt)
            return GatewayResult(ok=True, external_id="bank-77")

        gw.charge.side_effect = charge
        gw.refund.return_value = GatewayResult(ok=True, external_id="bank-77")
        with mock.patch("payments.services.get_gateway", return_value=gw):
            with self.assertRaisesMessage(services.PaymentError, "Повторное списание возвращено"):
                services.pay(self.appt, "service", _card(), actor=self.client_user)
        gw.refund.assert_called_once_with("bank-77", Decimal("2500.00"))
        self.assertEqual(Payment.objects.get(gateway_id="bank-77").status, Payment.Status.REFUNDED)

    def test_paid_race_refund_failure_leaves_unknown(self):
        gw = mock.Mock()
        gw.charge.side_effect = lambda *a, **k: (
            _competing_paid(self.appt), GatewayResult(ok=True, external_id="bank-78")
        )[1]
        gw.refund.return_value = GatewayResult(ok=False, error="Банк отклонил возврат")
        with mock.patch("payments.services.get_gateway", return_value=gw):
            with self.assertRaisesMessage(services.PaymentError, "Банк не подтвердил возврат"):
                services.pay(self.appt, "service", _card(), actor=self.client_user)
        payment = Payment.objects.get(gateway_id="bank-78")
        self.assertEqual(payment.status, Payment.Status.UNKNOWN)
        self.assertTrue(AuditEvent.objects.filter(action="payment.refund_failed").exists())

    def test_bank_success_after_admin_marked_not_charged(self):
        """Админ отметил «Не списано», пока шёл повтор, а банк подтвердил списание: платёж снова на проверке."""
        payment = self.unknown_payment()
        gw = mock.Mock()

        def charge(*args, **kwargs):
            services.resolve_unknown(payment, False, actor=self.admin)
            return GatewayResult(ok=True, external_id="bank-80")

        gw.charge.side_effect = charge
        with mock.patch("payments.services.get_gateway", return_value=gw):
            with self.assertRaises(services.PaymentError) as ctx:
                services.pay(self.appt, "service", _card(), actor=self.client_user, operation_id="a" * 32)
        self.assertTrue(ctx.exception.retry_same_key)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.UNKNOWN)
        self.assertEqual(payment.gateway_id, "bank-80")

    def test_audit_object_has_kind_amount_method(self):
        payment = services.pay(self.appt, "service", _card(), actor=self.client_user)
        event = AuditEvent.objects.get(action="payment.paid")
        self.assertEqual(event.object, f"Payment#{payment.pk} service 2500.00 card")
        cash = services.mark_paid(self.appt, "visit", actor=self.admin)
        self.assertEqual(AuditEvent.objects.get(action="payment.mark_paid").object, f"Payment#{cash.pk} visit 1500.00 cash")


class RefundTests(Base):
    def paid(self, **extra):
        defaults = {"external_id": f"ml-{self.appt.pk}-service-{'c' * 32}", "gateway_id": "bank-99"}
        defaults.update(extra)
        return Payment.objects.create(
            appointment=self.appt, kind="service", amount=Decimal("2500.00"), status=Payment.Status.PAID, **defaults
        )

    def test_refund_uses_gateway_id(self):
        payment = self.paid()
        gw = mock.Mock()
        gw.refund.return_value = GatewayResult(ok=True, external_id="bank-99")
        with mock.patch("payments.services.get_gateway", return_value=gw):
            services.refund(payment, actor=self.admin)
        gw.refund.assert_called_once_with("bank-99", Decimal("2500.00"))
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.REFUNDED)

    def test_refund_falls_back_to_external_id(self):
        """Платежи, созданные до появления gateway_id, возвращаются по external_id."""
        payment = self.paid(gateway_id="")
        gw = mock.Mock()
        gw.refund.return_value = GatewayResult(ok=True)
        with mock.patch("payments.services.get_gateway", return_value=gw):
            services.refund(payment, actor=self.admin)
        gw.refund.assert_called_once_with(payment.external_id, Decimal("2500.00"))

    def test_refund_failure_is_logged_and_payment_stays_paid(self):
        payment = self.paid()
        gw = mock.Mock()
        gw.refund.side_effect = RuntimeError("boom")
        with mock.patch("payments.services.get_gateway", return_value=gw):
            with self.assertRaisesMessage(services.PaymentError, "Возврат не оформлен"):
                services.refund(payment, actor=self.admin)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        event = AuditEvent.objects.get(action="payment.refund_failed")
        self.assertEqual(event.user, self.admin)
        self.assertEqual(event.object, f"Payment#{payment.pk} service 2500.00 card")


class ResolveUnknownTests(Base):
    def test_charged_marks_paid(self):
        payment = self.unknown_payment()
        services.resolve_unknown(payment, True, actor=self.admin)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertTrue(AuditEvent.objects.filter(action="payment.resolve_paid", user=self.admin).exists())

    def test_not_charged_marks_error_and_unblocks_payment(self):
        payment = self.unknown_payment()
        services.resolve_unknown(payment, False, actor=self.admin)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.ERROR)
        self.assertTrue(AuditEvent.objects.filter(action="payment.resolve_error").exists())
        self.assertEqual(self.client.post(self.url, card_data()).status_code, 302)

    def test_only_admin_and_only_unknown(self):
        payment = self.unknown_payment()
        with self.assertRaises(services.PaymentError):
            services.resolve_unknown(payment, True, actor=self.client_user)
        services.resolve_unknown(payment, False, actor=self.admin)
        with self.assertRaisesMessage(services.PaymentError, "не требует проверки"):
            services.resolve_unknown(payment, True, actor=self.admin)

    def test_charged_conflicts_with_existing_paid(self):
        payment = self.unknown_payment()
        Payment.objects.create(
            appointment=self.appt, kind="service", amount=Decimal("2500.00"), status=Payment.Status.PAID,
            external_id="cash-x",
        )
        with self.assertRaisesMessage(services.PaymentError, "другим платежом"):
            services.resolve_unknown(payment, True, actor=self.admin)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.UNKNOWN)

    def test_admin_list_buttons_and_view(self):
        payment = self.unknown_payment()
        self.client.force_login(self.admin)
        page = self.client.get(reverse("appointments:admin_list"))
        url = reverse("payments:admin_resolve", args=[payment.pk])
        self.assertContains(page, url, count=2)
        self.assertContains(page, "Списание подтверждено")
        self.assertContains(page, "Не списано")
        self.assertContains(page, "Требует проверки")

        response = self.client.post(url, {"charged": "1"})
        self.assertRedirects(response, reverse("appointments:admin_list"), fetch_redirect_response=False)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertIn("списание подтверждено", str(list(get_messages(response.wsgi_request))[0]))
        # Повторное нажатие — понятная ошибка, а не 500
        response = self.client.post(url, {"charged": "0"}, follow=True)
        self.assertContains(response, "не требует проверки")

    def test_view_requires_admin_and_post(self):
        payment = self.unknown_payment()
        url = reverse("payments:admin_resolve", args=[payment.pk])
        self.assertEqual(self.client.post(url, {"charged": "1"}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 405)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.UNKNOWN)


class CardDataProtectionTests(Base):
    def test_sensitive_post_parameters_and_never_cache(self):
        response = self.client.post(self.url, card_data(number=DECLINED_CARD))
        self.assertEqual(
            set(response.wsgi_request.sensitive_post_parameters), {"card_number", "cvc", "expiry", "holder"}
        )
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("no-store", self.client.get(self.url)["Cache-Control"])

    def test_card_fields_autocomplete_off(self):
        html = self.client.get(self.url).content.decode()
        for name in ("card_number", "expiry", "cvc", "holder"):
            tag = re.search(rf'<input[^>]*name="{name}"[^>]*>', html).group(0)
            self.assertIn('autocomplete="off"', tag, name)
        self.assertNotIn("cc-number", html)

    def test_non_ascii_digits_in_card_number_rejected(self):
        """«²» проходил str.isdigit(), а int("²") в проверке Луна давал ошибку 500."""
        for number in ("411111111111111²", "٤١١١١١١١١١١١١١١١"):
            with self.subTest(number=number):
                response = self.client.post(self.url, card_data(number=number))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "16 цифр")
        self.assertFalse(Payment.objects.exists())


class FilterTests(SimpleTestCase):
    def test_rub_shows_kopecks_only_when_not_whole(self):
        self.assertEqual(rub(Decimal("1500.00")), "1\xa0500\xa0₽")
        self.assertEqual(rub(Decimal("1500.50")), "1\xa0500,50\xa0₽")
        self.assertEqual(rub(Decimal("0.05")), "0,05\xa0₽")
        self.assertEqual(rub("abc"), "abc")
        self.assertEqual(rub("NaN"), "NaN")

    def test_badge_unknown(self):
        self.assertIn("Требует проверки", badge("unknown"))
        self.assertIn("badge--red", badge("unknown"))
