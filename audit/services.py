"""Запись событий в журнал. Вызывается из сервисного слоя других модулей."""
import ipaddress

from .models import AuditEvent


def _valid_ip(value):
    """Строка с корректным IPv4/IPv6-адресом или None."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(request):
    """
    IP клиента с учётом заголовка обратного прокси nginx.

    Берётся первый адрес из X-Forwarded-For, если это корректный IP-адрес;
    иначе — REMOTE_ADDR (тоже с проверкой), иначе None. Мусор в заголовке
    не должен приводить к ошибке БД при записи в поле GenericIPAddressField.
    """
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = _valid_ip(forwarded.split(",")[0]) if forwarded else None
    return ip or _valid_ip(request.META.get("REMOTE_ADDR"))


def log(user, action, obj="", request=None):
    """
    Добавляет событие в журнал.

    user    — пользователь (или None для анонимного действия);
    action  — код действия, например «appointment.create», «payment.paid», «auth.login»;
    obj     — объект: модель (будет записано «Appointment#12») или строка;
    request — HTTP-запрос, из которого берётся IP-адрес.
    """
    if hasattr(obj, "pk"):
        obj = f"{obj.__class__.__name__}#{obj.pk}"
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    return AuditEvent.objects.create(user=user, action=action, object=str(obj)[:128], ip=client_ip(request))
