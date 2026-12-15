"""Тесты адаптеров платёжного шлюза и проверок данных карты."""
import http.client
import io
import json
import socket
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

    def test_unavailable_is_definite_failure(self):
        result = StubGateway().charge(Decimal("100"), card("4000000000000119"), "тест", "key-u")
        self.assertFalse(result.ok)
        self.assertFalse(result.uncertain)

    def test_uncertain_then_idempotent_success(self):
        """0127: ответ банка потерян, но деньги списаны — повтор с тем же ключом возвращает успех."""
        gw = StubGateway()
        first = gw.charge(Decimal("100"), card("4000000000000127"), "тест", "key-x")
        self.assertFalse(first.ok)
        self.assertTrue(first.uncertain)
        second = gw.charge(Decimal("100"), card("4000000000000127"), "тест", "key-x")
        self.assertTrue(second.ok)
        self.assertEqual(second.external_id, "key-x")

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
        """Соединение отклонено — запрос не дошёл до банка: определённая неудача, деньги не списаны."""
        error = urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            result = self.gw.charge(Decimal("100"), card(), "тест", "key-3")
        self.assertFalse(result.ok)
        self.assertFalse(result.uncertain)
        self.assertIn("недоступен", result.error)


    # --- Неопределённый результат: банк мог списать деньги -----------------
    def _charge_with(self, **patch):
        with mock.patch("urllib.request.urlopen", **patch):
            return self.gw.charge(Decimal("100"), card(), "тест", "key-4")

    def assert_uncertain(self, result):
        self.assertFalse(result.ok)
        self.assertTrue(result.uncertain)
        self.assertIn("не подтвердил", result.error)

    def test_dns_failure_is_definite(self):
        result = self._charge_with(side_effect=urllib.error.URLError(socket.gaierror(8, "nodename nor servname")))
        self.assertFalse(result.ok)
        self.assertFalse(result.uncertain)

    def test_timeout_is_uncertain(self):
        for exc in (TimeoutError("timed out"), socket.timeout("timed out"), urllib.error.URLError(TimeoutError()),
                    urllib.error.URLError("timeout"), ConnectionResetError(54, "reset")):
            with self.subTest(exc=exc):
                self.assert_uncertain(self._charge_with(side_effect=exc))

    def test_incomplete_read_is_uncertain(self):
        """http.client.IncompleteRead не наследует OSError и раньше выходил из _post необработанным."""
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = http.client.IncompleteRead(b'{"status": "succ')
        self.assert_uncertain(self._charge_with(return_value=response))

    def test_remote_disconnected_is_uncertain(self):
        self.assert_uncertain(self._charge_with(side_effect=http.client.RemoteDisconnected("closed")))

    def test_non_dict_json_is_uncertain(self):
        """Тело-список раньше давало AttributeError на data.get() вне обработчика ошибок."""
        for body in (b"[1, 2]", b'"ok"', b"null", b"not json", b"\xff\xfe"):
            with self.subTest(body=body):
                self.assert_uncertain(self._charge_with(return_value=_Response(body)))

    def test_unknown_status_is_uncertain(self):
        body = json.dumps({"status": "processing", "id": "op-9"}).encode()
        self.assert_uncertain(self._charge_with(return_value=_Response(body)))

    def test_5xx_is_uncertain(self):
        for body in (b"<html>Bad gateway</html>", json.dumps({"message": "Internal error"}).encode()):
            with self.subTest(body=body):
                error = urllib.error.HTTPError("https://bank.example", 502, "Bad Gateway", {}, io.BytesIO(body))
                self.assert_uncertain(self._charge_with(side_effect=error))

    def test_409_is_uncertain(self):
        error = urllib.error.HTTPError("https://bank.example", 409, "Conflict", {}, io.BytesIO(b"{}"))
        self.assert_uncertain(self._charge_with(side_effect=error))

    def test_4xx_without_json_is_definite(self):
        error = urllib.error.HTTPError("https://bank.example", 401, "Unauthorized", {}, io.BytesIO(b"denied"))
        result = self._charge_with(side_effect=error)
        self.assertFalse(result.ok)
        self.assertFalse(result.uncertain)

    def test_5xx_explicit_decline_is_definite(self):
        body = json.dumps({"status": "declined", "message": "Карта заблокирована"}).encode()
        error = urllib.error.HTTPError("https://bank.example", 503, "Unavailable", {}, io.BytesIO(body))
        result = self._charge_with(side_effect=error)
        self.assertFalse(result.uncertain)
        self.assertEqual(result.error, "Карта заблокирована")

    def test_refund_uses_bank_id_and_idempotency_key(self):
        body = json.dumps({"status": "succeeded"}).encode()
        with mock.patch("urllib.request.urlopen", return_value=_Response(body)) as urlopen:
            result = self.gw.refund("op-1/x", Decimal("10.50"))
        self.assertTrue(result.ok)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://bank.example/api/payments/op-1%2Fx/refund")
        self.assertEqual(request.get_header("Idempotency-key"), "refund-op-1/x")
        self.assertEqual(json.loads(request.data), {"amount": 1050})

    def test_refund_network_failure(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError()):
            result = self.gw.refund("op-1", Decimal("10"))
        self.assertFalse(result.ok)
        self.assertTrue(result.uncertain)

    def test_sensitive_variables_applied(self):
        """Номер карты, CVC и токен скрыты в отчётах Django об ошибках."""
        body = json.dumps({"status": "succeeded", "id": "op-1"}).encode()
        with mock.patch("urllib.request.urlopen", return_value=_Response(body)):
            self.gw.charge(Decimal("100"), card(), "тест", "key-5")
        self.assertEqual(BankGateway.charge.sensitive_variables, ("card",))
        self.assertIn("payload", BankGateway._post.sensitive_variables)
        self.assertIn("request", BankGateway._post.sensitive_variables)
        self.assertNotIn("secret-token", repr(self.gw))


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
