"""Тесты адаптеров платёжного шлюза и проверок данных карты."""
import io
import json
import urllib.error
from datetime import date
from decimal import Decimal
from unittest import mock

from django import forms
from django.test import SimpleTestCase, override_settings

from payments.forms import luhn_ok, parse_expiry
from payments.gateway import BankGateway, Card, StubGateway, get_gateway


def card(number="4111111111111111"):
    return Card(number=number, exp_month=12, exp_year=2030, cvc="123")


class StubGatewayTests(SimpleTestCase):
    def test_success_and_idempotency(self):
        gw = StubGateway()
        first = gw.charge(Decimal("100"), card(), "тест", "key-1")
        second = gw.charge(Decimal("100"), card(), "тест", "key-1")
        self.assertTrue(first.ok)
        self.assertEqual(first.external_id, "key-1")
        self.assertIs(first, second)

    def test_declined(self):
        result = StubGateway().charge(Decimal("100"), card("4000000000000002"), "тест", "key-2")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Карта отклонена банком")

    def test_refund(self):
        self.assertTrue(StubGateway().refund("key-1", Decimal("100")).ok)

    def test_card_repr_hides_number(self):
        c = card()
        self.assertNotIn("4111111111111111", repr(c))
        self.assertNotIn("123", str(c))
        self.assertEqual(c.last4, "1111")

    @override_settings(PAYMENT_MODE="stub")
    def test_get_gateway_stub(self):
        self.assertIsInstance(get_gateway(), StubGateway)

    @override_settings(PAYMENT_MODE="bank", PAYMENT_BANK_URL="https://bank.example/api", PAYMENT_BANK_TOKEN="t")
    def test_get_gateway_bank(self):
        self.assertIsInstance(get_gateway(), BankGateway)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class BankGatewayTests(SimpleTestCase):
    def setUp(self):
        self.gw = BankGateway(base_url="https://bank.example/api", token="secret-token")

    def test_requires_https(self):
        with self.assertRaises(ValueError):
            BankGateway(base_url="http://bank.example/api", token="t")

    def test_charge_success(self):
        body = json.dumps({"status": "succeeded", "id": "op-1"}).encode()
        with mock.patch("urllib.request.urlopen", return_value=_Response(body)) as urlopen:
            result = self.gw.charge(Decimal("1500.00"), card(), "Запись №1", "key-1")
        self.assertTrue(result.ok)
        self.assertEqual(result.external_id, "op-1")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://bank.example/api/payments")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        self.assertEqual(request.get_header("Idempotency-key"), "key-1")
        payload = json.loads(request.data)
        self.assertEqual(payload["amount"], 150000)
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 10)

    def test_charge_declined(self):
        body = json.dumps({"status": "declined", "message": "Недостаточно средств"}).encode()
        error = urllib.error.HTTPError("https://bank.example", 402, "Payment Required", {}, io.BytesIO(body))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            result = self.gw.charge(Decimal("100"), card(), "тест", "key-2")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Недостаточно средств")

    def test_network_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("timeout")):
            result = self.gw.charge(Decimal("100"), card(), "тест", "key-3")
        self.assertFalse(result.ok)
        self.assertIn("недоступен", result.error)


class CardValidationTests(SimpleTestCase):
    def test_luhn(self):
        self.assertTrue(luhn_ok("4111111111111111"))
        self.assertTrue(luhn_ok("4000000000000002"))
        self.assertFalse(luhn_ok("4111111111111112"))

    def test_parse_expiry_formats(self):
        today = date(2026, 12, 15)
        self.assertEqual(parse_expiry("12/30", today), (12, 2030))
        self.assertEqual(parse_expiry("12/2030", today), (12, 2030))
        self.assertEqual(parse_expiry("1230", today), (12, 2030))
        self.assertEqual(parse_expiry("12/26", today), (12, 2026))  # действует до конца месяца

    def test_parse_expiry_errors(self):
        today = date(2026, 12, 15)
        for value, text in [("01/20", "истёк"), ("11/26", "истёк"), ("13/30", "Месяц"), ("ab", "Неверный срок"),
                            ("12/99", "Неверный год")]:
            with self.assertRaisesMessage(forms.ValidationError, text):
                parse_expiry(value, today)
