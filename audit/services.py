"""Запись событий в журнал. Вызывается из сервисного слоя других модулей."""
from .models import AuditEvent


def client_ip(request):
    """IP клиента с учётом заголовка обратного прокси nginx."""
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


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
