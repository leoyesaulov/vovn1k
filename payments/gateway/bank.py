"""
Клиент тестового контура банка: REST по HTTPS (РПЗ, п. 2.2.1).

Протокол обмена (JSON, авторизация по токену Bearer из PAYMENT_BANK_TOKEN):
  POST {PAYMENT_BANK_URL}/payments
       заголовок Idempotency-Key: <идентификатор операции клиники>
       {"operation_id", "amount" (копейки), "currency": "RUB", "description",
        "card": {"number", "exp_month", "exp_year", "cvc", "holder"}}
       → {"status": "succeeded" | "declined", "id": "...", "message": "..."}
  POST {PAYMENT_BANK_URL}/payments/<id банка>/refund  {"amount"}
       заголовок Idempotency-Key: refund-<id банка>
       → {"status": "succeeded" | ...}

Оплата через СБП тестовым контуром банка не поддерживается: charge_sbp() сразу
возвращает определённый отказ, запрос в банк не отправляется и деньги не списываются.

Данные карты передаются банку напрямую и нигде не сохраняются и не журналируются.

Результат запроса делится на три случая:
  * определённый ответ банка (успех или отказ);
  * запрос заведомо не дошёл до банка (соединение отклонено, адрес не найден) —
    деньги не списаны, запись остаётся «Не оплачена» (РПЗ, разд. 3, У7);
  * результат неизвестен (тайм-аут, обрыв связи, ответ 5xx или некорректное
    тело ответа) — банк мог списать деньги, поэтому GatewayResult.uncertain=True.
"""
import json
import logging
import socket
import urllib.error
import urllib.request
from decimal import Decimal
from typing import NamedTuple
from urllib.parse import quote, urlparse

from django.conf import settings
from django.views.decorators.debug import sensitive_variables

from .base import GatewayResult, PaymentGateway

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10
UNAVAILABLE_MESSAGE = "Платёжный сервис временно недоступен. Повторите попытку позже"
UNCERTAIN_MESSAGE = "Банк не подтвердил результат операции"
DECLINED_MESSAGE = "Карта отклонена банком"
REFUND_DECLINED_MESSAGE = "Банк отклонил возврат"
SBP_UNSUPPORTED_MESSAGE = "СБП не поддерживается платёжным шлюзом банка"
MESSAGE_MAX = 200
BANK_ID_MAX = 64


def _uncertain_code(code):
    """5xx — банк мог успеть провести операцию; 409 — операция с этим ключом ещё выполняется."""
    return code is None or code >= 500 or code == 409


def _kopecks(amount):
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


class _Reply(NamedTuple):
    """Ответ банка: HTTP-код и тело-словарь; при сбое связи code и data — None."""

    code: int | None = None
    data: dict | None = None
    uncertain: bool = False


def _not_delivered(exc):
    """Запрос заведомо не дошёл до банка: соединение отклонено или адрес не найден."""
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        return isinstance(exc.reason, (ConnectionRefusedError, socket.gaierror))
    return isinstance(exc, (ConnectionRefusedError, socket.gaierror))


def _json_dict(raw):
    """Разбирает тело ответа; None, если это не JSON-объект."""
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:  # в том числе UnicodeDecodeError
        return None
    return data if isinstance(data, dict) else None


def _message(data, default):
    """Текст ошибки банка для пользователя: только строка разумной длины."""
    message = data.get("message")
    if isinstance(message, str) and message.strip():
        return message.strip()[:MESSAGE_MAX]
    return default


class BankGateway(PaymentGateway):
    mode = "bank"
    supports_sbp = False

    def __init__(self, base_url=None, token=None, timeout=TIMEOUT_SECONDS):
        self.base_url = (base_url if base_url is not None else settings.PAYMENT_BANK_URL).rstrip("/")
        self.token = token if token is not None else settings.PAYMENT_BANK_TOKEN
        self.timeout = timeout
        host = urlparse(self.base_url).hostname or ""
        # Обмен с банком — только по HTTPS; HTTP допустим лишь для локального макета банка
        if self.base_url and not (self.base_url.startswith("https://") or host in {"localhost", "127.0.0.1"}):
            raise ValueError("PAYMENT_BANK_URL должен начинаться с https://")

    def __repr__(self):
        # Токен банка не попадает в отчёты об ошибках и логи
        return f"BankGateway({self.base_url!r})"

    @sensitive_variables("payload", "request", "headers")
    def _post(self, path, payload, idempotency_key=None):
        """
        Отправляет POST-запрос и возвращает _Reply. Никогда не вызывает исключений:
        любой сбой превращается в «не доставлено» или «результат неизвестен».
        """
        if not self.base_url:
            logger.error("Не задан PAYMENT_BANK_URL")
            return _Reply()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {self.token}",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            request = urllib.request.Request(
                self.base_url + path, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = _json_dict(response.read())
                code = getattr(response, "status", None) or 200
            if data is None:
                logger.warning("Банк вернул HTTP %s с некорректным телом (%s)", code, path)
                return _Reply(code=code, uncertain=True)
            return _Reply(code=code, data=data)
        except urllib.error.HTTPError as exc:
            # 4xx/5xx с телом JSON — штатный ответ банка (например, отказ по карте)
            try:
                data = _json_dict(exc.read())
            except Exception:  # noqa: BLE001 — обрыв при чтении тела ошибки
                data = None
            if data is None:
                logger.warning("Банк вернул HTTP %s без JSON (%s)", exc.code, path)
                # 5xx/409: результат неизвестен; прочие 4xx: запрос отклонён целиком
                return _Reply(code=exc.code, uncertain=_uncertain_code(exc.code))
            return _Reply(code=exc.code, data=data)
        except Exception as exc:  # noqa: BLE001 — URLError, тайм-аут, http.client.HTTPException и др.
            # В журнал попадает только тип ошибки и адрес метода — без данных карты
            logger.warning("Платёжный шлюз недоступен (%s): %s", path, exc.__class__.__name__)
            return _Reply(uncertain=not _not_delivered(exc))

    @sensitive_variables("card")
    def charge(self, amount, card, description, idempotency_key):
        reply = self._post(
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
        data = reply.data
        if data is None:
            if reply.uncertain:
                return GatewayResult(ok=False, error=UNCERTAIN_MESSAGE, uncertain=True)
            return GatewayResult(ok=False, error=UNAVAILABLE_MESSAGE)
        status = data.get("status")
        if status == "succeeded" and reply.code < 300:
            return GatewayResult(ok=True, external_id=self._bank_id(data, idempotency_key))
        if status == "declined" or (400 <= reply.code < 500 and not _uncertain_code(reply.code)):
            return GatewayResult(ok=False, error=_message(data, DECLINED_MESSAGE))
        # Ответ 5xx или неизвестный статус («processing» и т. п.): деньги могли быть списаны
        logger.warning("Банк вернул неопределённый результат оплаты: HTTP %s", reply.code)
        return GatewayResult(ok=False, error=UNCERTAIN_MESSAGE, uncertain=True)

    @staticmethod
    def _bank_id(data, idempotency_key):
        """Идентификатор операции банка для последующего возврата."""
        bank_id = data.get("id")
        if isinstance(bank_id, (str, int)) and not isinstance(bank_id, bool) and 0 < len(str(bank_id)) <= BANK_ID_MAX:
            return str(bank_id)
        # Деньги списаны, но идентификатор не пришёл: сохраняем ключ операции клиники
        logger.warning("Банк не вернул корректный идентификатор операции")
        return idempotency_key

    def charge_sbp(self, amount, description, idempotency_key):
        # Определённый отказ без обращения к банку: деньги не списаны, повтор не нужен
        return GatewayResult(ok=False, error=SBP_UNSUPPORTED_MESSAGE)

    def refund(self, external_id, amount):
        reply = self._post(
            f"/payments/{quote(external_id, safe='')}/refund",
            {"amount": _kopecks(amount)},
            idempotency_key=f"refund-{external_id}",
        )
        data = reply.data
        if data is None:
            if reply.uncertain:
                return GatewayResult(ok=False, error=UNCERTAIN_MESSAGE, uncertain=True)
            return GatewayResult(ok=False, error=UNAVAILABLE_MESSAGE)
        if data.get("status") == "succeeded" and reply.code < 300:
            return GatewayResult(ok=True, external_id=external_id)
        return GatewayResult(
            ok=False, error=_message(data, REFUND_DECLINED_MESSAGE), uncertain=_uncertain_code(reply.code)
        )
