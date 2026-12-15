"""Запись на приём (таблица appointments, листинг 1 РПЗ)."""
from django.conf import settings
from django.db import models


class Appointment(models.Model):
    """Связывает клиента, слот и услугу; комментарий; статус."""

    class Status(models.TextChoices):
        CREATED = "created", "Создана"
        CHANGED = "changed", "Изменена"
        CANCELLED = "cancelled", "Отменена"

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="appointments", verbose_name="Клиент"
    )
    slot = models.ForeignKey("schedule.Slot", on_delete=models.PROTECT, related_name="appointments", verbose_name="Слот")
    service = models.ForeignKey("catalog.Service", on_delete=models.PROTECT, related_name="appointments", verbose_name="Услуга")
    comment = models.CharField("Комментарий", max_length=500, blank=True)
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.CREATED)
    # Цена услуги фиксируется на момент записи (п. 2.1.2 РПЗ)
    price = models.DecimalField("Цена услуги, ₽", max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField("Создана", auto_now_add=True)
    updated_at = models.DateTimeField("Изменена", auto_now=True)

    class Meta:
        verbose_name = "запись на приём"
        verbose_name_plural = "записи на приём"
        ordering = ["slot__start_at"]
        constraints = [
            # Не более одной неотменённой записи на слот — даже при ошибке в коде (ФТ-9)
            models.UniqueConstraint(
                fields=["slot"],
                condition=~models.Q(status="cancelled"),
                name="uniq_active_appointment_per_slot",
            ),
        ]
        indexes = [models.Index(fields=["status"])]

    def __str__(self):
        return f"Запись №{self.pk}: {self.client.short_name} → {self.slot}"

    @property
    def is_active(self):
        return self.status != self.Status.CANCELLED

    @property
    def doctor(self):
        return self.slot.doctor

    @property
    def is_paid(self):
        """
        Есть ли по записи успешная оплата любого вида (услуга или приём).

        Единое правило для меток «Оплачена» / «Не оплачена», запрета удаления
        и отмены (services._is_paid) и сводного статуса payments.services.payment_state.
        Если платежи загружены через prefetch_related, повторного запроса нет.
        """
        cache = getattr(self, "_prefetched_objects_cache", {})
        if "payments" in cache:
            return any(p.status == "paid" for p in cache["payments"])
        return self.payments.filter(status="paid").exists()

    @property
    def is_service_paid(self):
        """Оплачена ли именно услуга (от неё зависит цена записи)."""
        cache = getattr(self, "_prefetched_objects_cache", {})
        if "payments" in cache:
            return any(p.status == "paid" and p.kind == "service" for p in cache["payments"])
        return self.payments.filter(status="paid", kind="service").exists()
