"""
Шаблонные фильтры интерфейса.

Использование в шаблоне: {% load ui %}
  {{ appointment.status|badge }}        — цветная метка статуса с текстом
  {{ "paid"|badge }}                     — метка оплаты
  {{ service.price|rub }}                — «1 500 ₽»
"""
from decimal import Decimal, InvalidOperation

from django import template
from django.utils.html import format_html

register = template.Library()

# Цвет и текст метки по коду статуса (РПЗ табл. 11, руководство пользователя табл. 3).
# Цвет никогда не единственный носитель информации — текст метки обязателен.
BADGES = {
    # Записи
    "created": ("blue", "Создана"),
    "changed": ("orange", "Изменена"),
    "cancelled": ("red", "Отменена"),
    # Оплата
    "paid": ("green", "Оплачена"),
    "unpaid": ("orange", "Не оплачена"),
    "pending": ("orange", "Не оплачена"),
    "error": ("red", "Ошибка оплаты"),
    "refunded": ("grey", "Возврат"),
    # Обращения
    "open": ("blue", "Открыто"),
    "in_progress": ("orange", "В работе"),
    "answered": ("green", "Отвечено"),
    "closed": ("grey", "Закрыто"),
}


@register.filter
def badge(code, label=None):
    """Возвращает HTML метки статуса. Необязательный аргумент заменяет текст."""
    color, text = BADGES.get(str(code), ("grey", str(code)))
    return format_html('<span class="badge badge--{}">{}</span>', color, label or text)


@register.filter
def rub(value):
    """Сумма в рублях: целое число с разделением разрядов, «1 500 ₽»."""
    try:
        number = int(Decimal(value).quantize(Decimal("1")))
    except (InvalidOperation, TypeError, ValueError):
        return value
    return f"{number:,}".replace(",", " ") + " ₽"
