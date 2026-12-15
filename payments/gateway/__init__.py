"""
Адаптеры платёжного шлюза: заглушка и клиент тестового контура банка (РПЗ, табл. 10).

Режим выбирается переменной окружения PAYMENT_MODE: stub (по умолчанию) или bank.
"""
from django.conf import settings

from .bank import BankGateway
from .base import Card, GatewayError, GatewayResult, PaymentGateway
from .stub import StubGateway

__all__ = ["BankGateway", "Card", "GatewayError", "GatewayResult", "PaymentGateway", "StubGateway", "get_gateway"]

# Один экземпляр заглушки на процесс: она помнит ключи идемпотентности
_stub = StubGateway()


def get_gateway():
    """Возвращает адаптер шлюза по настройке PAYMENT_MODE."""
    mode = (getattr(settings, "PAYMENT_MODE", "stub") or "stub").lower()
    if mode == "bank":
        return BankGateway()
    if mode != "stub":
        raise ValueError(f"Неизвестный режим платёжного сервиса: {mode}")
    return _stub
