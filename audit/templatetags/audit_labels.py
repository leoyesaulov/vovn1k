"""
Фильтры журнала событий.

Использование в шаблоне: {% load audit_labels %}
  {{ event.action|action_label }}   — «Вход в систему»
  {{ event.object|object_label }}   — «Запись №12»
  {{ event.action|action_badge }}   — цвет метки события (badge--…)
"""
from django import template

from audit import labels

register = template.Library()


@register.filter
def action_label(code):
    return labels.action_label(code)


@register.filter
def object_label(value):
    return labels.object_label(value)


@register.filter
def action_badge(code):
    """Цвет метки события: «red», «orange», «green» или «blue»."""
    return labels.action_color(code)
