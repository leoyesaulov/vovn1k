"""
Ограничение частоты попыток входа (защита от подбора пароля).

Счётчик неудачных попыток берётся из журнала событий (auth.login_failed),
поэтому ограничение действует сразу для всех рабочих процессов gunicorn
и не требует внешнего хранилища (кэша, Redis).
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from audit.models import AuditEvent

from .models import normalize_phone

# Не более 5 неудачных попыток на один логин и 20 — с одного IP-адреса за 15 минут
MAX_FAILURES_PER_LOGIN = 5
MAX_FAILURES_PER_IP = 20
WINDOW = timedelta(minutes=15)

FAILED_ACTION = "auth.login_failed"
THROTTLED_ACTION = "auth.login_throttled"
THROTTLE_MESSAGE = "Слишком много неудачных попыток входа. Повторите попытку через 15 минут."

# Значение поля «Объект» журнала, если введённый логин не похож ни на e-mail, ни на телефон
UNKNOWN_LOGIN = "—"


def normalize_login(value):
    """
    Нормализованный логин: e-mail в нижнем регистре или телефон +7XXXXXXXXXX.

    Возвращает None, если введённое значение не является ни тем, ни другим —
    например, пользователь по ошибке ввёл пароль в поле логина. Такое значение
    в журнал не записывается.
    """
    value = (value or "").strip()
    if not value:
        return None
    if "@" in value:
        email = value.lower()
        if len(email) > 100:
            return None
        try:
            validate_email(email)
        except ValidationError:
            return None
        return email
    return normalize_phone(value) or None


def is_throttled(login, ip):
    """True, если для логина или IP-адреса превышен лимит неудачных попыток."""
    since = timezone.now() - WINDOW
    failures = AuditEvent.objects.filter(action=FAILED_ACTION, created_at__gte=since)
    if login and failures.filter(object=login).count() >= MAX_FAILURES_PER_LOGIN:
        return True
    if ip and failures.filter(ip=ip).count() >= MAX_FAILURES_PER_IP:
        return True
    return False
