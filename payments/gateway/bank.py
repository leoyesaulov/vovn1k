"""
Клиент тестового контура банка: REST по HTTPS (РПЗ, п. 2.2.1).

Протокол обмена (JSON, авторизация по токену Bearer из PAYMENT_BANK_TOKEN):
  POST {PAYMENT_BANK_URL}/payments
       заголовок Idempotency-Key: <идентификатор операции клиники>
       {"operation_id", "amount" (копейки), "currency": "RUB", "description",
        "card": {"number", "exp_month", "exp_year", "cvc", "holder"}}
       → {"status": "succeeded" | "declined", "id": "...", "message": "..."}
  POST {PAYMENT_BANK_URL}/payments/<id>/refund  {"amount"} → {"status": "succeeded" | ...}

Данные карты передаются банку напрямую и нигде не сохраняются и не журналируются.
При тайм-ауте или ошибке сети возвращается понятное сообщение, запись
остаётся «Не оплачена» (РПЗ, разд. 3, У7).
"""
import json
import logging
import urllib.error
import urllib.request
from decimal import Decimal
from urllib.parse import quote, urlparse

from django.conf import settings

from .base import GatewayResult, PaymentGateway

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10
UNAVAILABLE_MESSAGE = "Платёжный сервис временно недоступен. Повторите попытку позже"
DECLINED_MESSAGE = "Карта отклонена банком"


def _kopecks(amount):
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


class BankGateway(PaymentGateway):
    mode = "bank"

    def __init__(self, base_url=None, token=None, timeout=TIMEOUT_SECONDS):
        self.base_url = (base_url if base_url is not None else settings.PAYMENT_BANK_URL).rstrip("/")
        self.token = token if token is not None else settings.PAYMENT_BANK_TOKEN
        self.timeout = timeout
        host = urlparse(self.base_url).hostname or ""
        # Обмен с банком — только по HTTPS; HTTP допустим лишь для локального макета банка
        if self.base_url and not (self.base_url.startswith("https://") or host in {"localhost", "127.0.0.1"}):
            raise ValueError("PAYMENT_BANK_URL должен начинаться с https://")

    def _post(self, path, payload, idempotency_key=None):
        """Отправляет POST-запрос и возвращает разобранный JSON-ответ или None при сбое связи."""
        if not self.base_url:
            logger.error("Не задан PAYMENT_BANK_URL")
            return None
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {self.token}",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = urllib.request.Request(
            self.base_url + path, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            # 4xx/5xx с телом JSON — штатный ответ банка (например, отказ по карте)
            try:
                return json.loads(exc.read().decode("utf-8") or "{}")
            except (ValueError, OSError):
                logger.warning("Банк вернул HTTP %s без JSON (%s)", exc.code, path)
                return None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            # В журнал попадает только тип ошибки и адрес метода — без данных карты
            logger.warning("Платёжный шлюз недоступен (%s): %s", path, exc.__class__.__name__)
            return None

    def charge(self, amount, card, description, idempotency_key):
        data = self._post(
            "/payments",
            {
                "operation_id": idempotency_key,
                "amount": _kopecks(amount),
                "currency": "RUB",
                "description": description,
                "card": {
                    "number": card.number,
                    "exp_month": card.exp_month,
                    "exp_year": card.exp_year,
                    "cvc": card.cvc,
                    "holder": card.holder,
                },
            },
            idempotency_key=idempotency_key,
        )
        if data is None:
            return GatewayResult(ok=False, error=UNAVAILABLE_MESSAGE)
        if data.get("status") == "succeeded":
            return GatewayResult(ok=True, external_id=str(data.get("id") or idempotency_key))
        return GatewayResult(ok=False, error=data.get("message") or DECLINED_MESSAGE)

    def refund(self, external_id, amount):
        data = self._post(f"/payments/{quote(external_id, safe='')}/refund", {"amount": _kopecks(amount)})
        if data is None:
            return GatewayResult(ok=False, error=UNAVAILABLE_MESSAGE)
        if data.get("status") == "succeeded":
            return GatewayResult(ok=True, external_id=external_id)
        return GatewayResult(ok=False, error=data.get("message") or "Банк отклонил возврат")
