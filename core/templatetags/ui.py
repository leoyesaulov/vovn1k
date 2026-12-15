"""
Шаблонные фильтры интерфейса.

Использование в шаблоне: {% load ui %}
  {{ appointment.status|badge }}        — цветная метка статуса с текстом
  {{ "paid"|badge }}                     — метка оплаты
  {{ service.price|rub }}                — «1 500 ₽», с копейками — «1 500,50 ₽»
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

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
    "unknown": ("red", "Требует проверки"),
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
    """
    Сумма в рублях с разделением разрядов (неразрывные пробелы): «1 500 ₽».
    Копейки показываются, только если сумма не целая: «1 500,50 ₽»
    (раньше 1500,50 округлялось до «1 501 ₽»).
    """
    try:
        amount = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return value
    if not amount.is_finite():
        return value
    sign = "-" if amount < 0 else ""
    rubles, kopecks = divmod(int(abs(amount) * 100), 100)
    text = f"{rubles:,}".replace(",", "\u00a0")
    if kopecks:
        text += f",{kopecks:02d}"
    return f"{sign}{text}\u00a0₽"
