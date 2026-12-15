"""Журнал значимых событий (таблица audit_log, ФТ-10)."""
from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    """Кто, что, над каким объектом и когда сделал; IP-адрес."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="audit_events",
        verbose_name="Пользователь",
    )
    action = models.CharField("Действие", max_length=64)
    object = models.CharField("Объект", max_length=128, blank=True)
    ip = models.GenericIPAddressField("IP-адрес", null=True, blank=True)
    created_at = models.DateTimeField("Время", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "событие журнала"
        verbose_name_plural = "журнал событий"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%d.%m.%Y %H:%M} {self.action} {self.object}"
