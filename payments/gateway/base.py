"""
Интерфейс адаптера платёжного шлюза (РПЗ, п. 2.2.1: «слой адаптеров»).

Бизнес-логика оплаты (payments.services) работает только с этим интерфейсом,
поэтому заглушку можно заменить клиентом тестового контура банка без
изменения остального кода — достаточно поменять PAYMENT_MODE в .env.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Card:
    """
    Данные банковской карты. Живут только в памяти на время запроса:
    передаются шлюзу и никогда не сохраняются в БД и журнал (РПЗ, разд. 3, У6).
    """

    number: str  # 16 цифр без пробелов
    exp_month: int
    exp_year: int  # четыре цифры, например 2030
    cvc: str
    holder: str = ""

    @property
    def last4(self):
        return self.number[-4:]

    def __repr__(self):
        # Защита от случайного вывода полного номера и CVC в логи и трассировки
        return f"Card(**** **** **** {self.last4})"

    __str__ = __repr__


@dataclass(frozen=True)
class GatewayResult:
    """Результат операции шлюза: успех, идентификатор операции, текст ошибки для пользователя."""

    ok: bool
    external_id: str = ""
    error: str = ""


class GatewayError(Exception):
    """Шлюз недоступен или вернул некорректный ответ (деньги не списаны)."""


class PaymentGateway:
    """Базовый класс адаптера. Наследники реализуют списание и возврат."""

    #: Код режима для журнала и отладки
    mode = "base"

    def charge(self, amount, card, description, idempotency_key):
        """
        Списывает сумму amount (Decimal, рубли) с карты card.

        idempotency_key — уникальный идентификатор операции, назначенный клиникой:
        повторный запрос с тем же ключом не приводит к повторному списанию.
        Возвращает GatewayResult; при отказе банка ok=False и текст ошибки.
        """
        raise NotImplementedError

    def refund(self, external_id, amount):
        """Возвращает сумму amount по ранее проведённой операции external_id."""
        raise NotImplementedError
