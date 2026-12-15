"""Обращения клиентов в поддержку (таблица support_tickets)."""
from django.conf import settings
from django.core.validators import MinLengthValidator
from django.db import models


class Ticket(models.Model):
    """Тема, текст клиента, ответ администратора, статус."""

    class Topic(models.TextChoices):
        APPOINTMENT = "appointment", "Вопрос по записи"
        PAYMENT = "payment", "Оплата"
        TECHNICAL = "technical", "Технический вопрос"
        OTHER = "other", "Другое"

    class Status(models.TextChoices):
        OPEN = "open", "Открыто"
        IN_PROGRESS = "in_progress", "В работе"
        ANSWERED = "answered", "Отвечено"
        CLOSED = "closed", "Закрыто"

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="tickets", verbose_name="Клиент"
    )
    topic = models.CharField("Тема", max_length=20, choices=Topic.choices)
    message = models.TextField("Сообщение", max_length=1000, validators=[MinLengthValidator(10)])
    status = models.CharField("Статус", max_length=12, choices=Status.choices, default=Status.OPEN)
    answer = models.TextField("Ответ", max_length=2000, blank=True)
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="answered_tickets",
        verbose_name="Ответил",
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    answered_at = models.DateTimeField("Дата ответа", null=True, blank=True)

    class Meta:
        verbose_name = "обращение"
        verbose_name_plural = "обращения"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Обращение №{self.pk}: {self.get_topic_display()}"
