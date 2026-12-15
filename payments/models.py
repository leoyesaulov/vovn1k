"""Платежи по записям (таблица payments). Данные карты в БД не хранятся."""
from django.db import models


class Payment(models.Model):
    """Оплата услуги или приёма: вид, сумма, статус, идентификатор операции шлюза."""

    class Kind(models.TextChoices):
        SERVICE = "service", "Услуга"
        VISIT = "visit", "Приём"

    class Status(models.TextChoices):
        PENDING = "pending", "Не оплачена"
        PAID = "paid", "Оплачена"
        ERROR = "error", "Ошибка"
        REFUNDED = "refunded", "Возврат"

    appointment = models.ForeignKey(
        "appointments.Appointment", on_delete=models.PROTECT, related_name="payments", verbose_name="Запись"
    )
    kind = models.CharField("Вид оплаты", max_length=10, choices=Kind.choices, default=Kind.SERVICE)
    amount = models.DecimalField("Сумма, ₽", max_digits=10, decimal_places=2)
    status = models.CharField("Статус", max_length=10, choices=Status.choices, default=Status.PENDING)
    # Уникальный идентификатор операции — защита от двойной оплаты
    external_id = models.CharField("Идентификатор операции", max_length=64, unique=True)
    card_last4 = models.CharField("Последние 4 цифры карты", max_length=4, blank=True)
    created_at = models.DateTimeField("Создан", auto_now_add=True)
    updated_at = models.DateTimeField("Изменён", auto_now=True)

    class Meta:
        verbose_name = "платёж"
        verbose_name_plural = "платежи"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="payment_amount_non_negative"),
            # Одна успешная оплата каждого вида на запись
            models.UniqueConstraint(
                fields=["appointment", "kind"],
                condition=models.Q(status="paid"),
                name="uniq_paid_payment_per_kind",
            ),
        ]

    def __str__(self):
        return f"Платёж {self.external_id} ({self.get_status_display()})"
