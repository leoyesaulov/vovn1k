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
    """
    Результат операции шлюза: успех, идентификатор операции банка, текст ошибки для пользователя.

    uncertain=True — банк не дал определённого ответа (тайм-аут, обрыв связи,
    некорректный ответ): деньги могли быть списаны, повторять операцию можно
    только с тем же ключом идемпотентности.
    """

    ok: bool
    external_id: str = ""
    error: str = ""
    uncertain: bool = False


class GatewayError(Exception):
    """
    Сбой адаптера шлюза. Сервис оплаты считает любое исключение адаптера
    неопределённым результатом: списаны ли деньги, неизвестно.
    """


class PaymentGateway:
    """Базовый класс адаптера. Наследники реализуют списание картой, через СБП и возврат."""

    #: Код режима для журнала и отладки
    mode = "base"
    #: Поддерживает ли шлюз оплату через Систему быстрых платежей (СБП)
    supports_sbp = False

    def charge(self, amount, card, description, idempotency_key):
        """
        Списывает сумму amount (Decimal, рубли) с карты card.

        idempotency_key — уникальный идентификатор операции, назначенный клиникой:
        повторный запрос с тем же ключом не приводит к повторному списанию.
        Возвращает GatewayResult: при успехе external_id — идентификатор операции
        в банке; при отказе банка ok=False и текст ошибки; если результат
        неизвестен (тайм-аут, обрыв связи), дополнительно uncertain=True.
        """
        raise NotImplementedError

    def charge_sbp(self, amount, description, idempotency_key):
        """
        Списывает сумму amount через Систему быстрых платежей (СБП).

        Клиент подтверждает перевод по QR-коду в приложении своего банка; данные карты
        не передаются. Ключ идемпотентности и результат — как у charge(): GatewayResult
        с ok, external_id, error и uncertain.
        """
        raise NotImplementedError

    def refund(self, external_id, amount):
        """Возвращает сумму amount по операции банка external_id (Payment.gateway_id)."""
        raise NotImplementedError
