"""
Заглушка платёжного шлюза (ЛР №2, итерация 4: «заглушка, затем шлюз банка»).

Работает детерминированно и без обращения к сети, поэтому используется
в тестах и на демонстрационном стенде:
  * карта с номером, оканчивающимся на 0002, отклоняется банком;
  * карта, оканчивающаяся на 0119, имитирует недоступность шлюза
    (запрос не дошёл до банка, деньги не списаны);
  * карта, оканчивающаяся на 0127, имитирует потерю ответа банка: деньги списаны,
    но клиника получает неопределённый результат (uncertain=True); повторный
    запрос с тем же ключом возвращает успех — так работает идемпотентность банка;
  * остальные корректные карты (например, 4111 1111 1111 1111) проходят успешно;
  * оплата через СБП всегда проходит успешно (клиент «подтвердил» перевод по QR-коду).
Повторный запрос с тем же ключом идемпотентности возвращает прежний результат.
"""
from .base import GatewayResult, PaymentGateway

DECLINED_SUFFIX = "0002"
UNAVAILABLE_SUFFIX = "0119"
UNCERTAIN_SUFFIX = "0127"

DECLINED_MESSAGE = "Карта отклонена банком"
UNAVAILABLE_MESSAGE = "Платёжный сервис временно недоступен. Повторите попытку позже"
UNCERTAIN_MESSAGE = "Банк не подтвердил результат операции"


class StubGateway(PaymentGateway):
    mode = "stub"
    supports_sbp = True

    def __init__(self):
        # Результаты операций по ключу идемпотентности (только в памяти процесса)
        self._operations = {}

    def charge(self, amount, card, description, idempotency_key):
        if idempotency_key in self._operations:
            return self._operations[idempotency_key]
        if card.number.endswith(UNAVAILABLE_SUFFIX):
            # Недоступность сети не запоминается: следующая попытка может пройти
            return GatewayResult(ok=False, error=UNAVAILABLE_MESSAGE)
        if card.number.endswith(UNCERTAIN_SUFFIX):
            # «Банк» списал деньги, но ответ потерян: повтор с тем же ключом вернёт успех
            self._operations[idempotency_key] = GatewayResult(ok=True, external_id=idempotency_key)
            return GatewayResult(ok=False, error=UNCERTAIN_MESSAGE, uncertain=True)
        if card.number.endswith(DECLINED_SUFFIX):
            result = GatewayResult(ok=False, error=DECLINED_MESSAGE)
        else:
            # Идентификатор операции шлюза совпадает с ключом, назначенным клиникой
            result = GatewayResult(ok=True, external_id=idempotency_key)
        self._operations[idempotency_key] = result
        return result

    def charge_sbp(self, amount, description, idempotency_key):
        if idempotency_key not in self._operations:
            self._operations[idempotency_key] = GatewayResult(ok=True, external_id=idempotency_key)
        return self._operations[idempotency_key]

    def refund(self, external_id, amount):
        return GatewayResult(ok=True, external_id=external_id)
