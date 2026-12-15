"""Слоты расписания врача (таблица schedule_slots)."""
from django.db import models
from django.utils import timezone


class Slot(models.Model):
    """Интервал приёма 30 минут у врача: время начала, признак «открыт»."""

    doctor = models.ForeignKey("catalog.Doctor", on_delete=models.PROTECT, related_name="slots", verbose_name="Врач")
    start_at = models.DateTimeField("Начало приёма")
    is_open = models.BooleanField("Открыт для записи", default=True)

    class Meta:
        verbose_name = "слот расписания"
        verbose_name_plural = "слоты расписания"
        ordering = ["start_at"]
        constraints = [
            models.UniqueConstraint(fields=["doctor", "start_at"], name="uniq_slot_doctor_start"),
        ]
        indexes = [models.Index(fields=["start_at"])]

    def __str__(self):
        # Время показывается в часовом поясе клиники, а не в UTC
        return f"{self.doctor.user.short_name} — {timezone.localtime(self.start_at):%d.%m.%Y %H:%M}"
