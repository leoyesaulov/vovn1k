"""Формы модуля поддержки (ЛР №3, табл. 1.8 и 1.12)."""
from django import forms

from .models import Ticket

MESSAGE_MIN, MESSAGE_MAX = 10, 1000


def clean_text(value, label):
    """Убирает пробелы по краям и проверяет длину 10–1000 символов."""
    value = (value or "").strip()
    if len(value) < MESSAGE_MIN:
        raise forms.ValidationError(f"{label}: не менее {MESSAGE_MIN} символов.")
    if len(value) > MESSAGE_MAX:
        raise forms.ValidationError(f"{label}: не более {MESSAGE_MAX} символов.")
    return value


class TicketForm(forms.ModelForm):
    """Новое обращение клиента: тема и сообщение."""

    topic = forms.ChoiceField(
        label="Тема обращения",
        choices=[("", "— выберите тему —")] + list(Ticket.Topic.choices),
        error_messages={"required": "Выберите тему обращения.", "invalid_choice": "Выберите тему из списка."},
    )
    message = forms.CharField(
        label="Сообщение",
        widget=forms.Textarea(
            attrs={
                "rows": 5,
                "minlength": MESSAGE_MIN,
                "maxlength": MESSAGE_MAX,
                "data-counter": "1",
                "placeholder": "Опишите вопрос: от 10 до 1000 символов",
            }
        ),
        error_messages={"required": "Введите текст обращения."},
    )

    class Meta:
        model = Ticket
        fields = ["topic", "message"]

    def clean_message(self):
        return clean_text(self.cleaned_data.get("message"), "Сообщение")


class AnswerForm(forms.Form):
    """Ответ администратора на обращение."""

    answer = forms.CharField(
        label="Ответ клиенту",
        widget=forms.Textarea(
            attrs={
                "rows": 6,
                "minlength": MESSAGE_MIN,
                "maxlength": MESSAGE_MAX,
                "data-counter": "1",
                "placeholder": "Текст ответа: от 10 до 1000 символов",
            }
        ),
        error_messages={"required": "Введите текст ответа."},
    )

    def clean_answer(self):
        return clean_text(self.cleaned_data.get("answer"), "Ответ")


# Статусы, которые администратор выбирает вручную (руководство пользователя, операция 11).
# Статус «Отвечено» устанавливается автоматически при отправке ответа.
ADMIN_STATUS_CHOICES = [
    (Ticket.Status.OPEN, "Открыто"),
    (Ticket.Status.IN_PROGRESS, "В работе"),
    (Ticket.Status.CLOSED, "Закрыто"),
]


class StatusForm(forms.Form):
    """Смена статуса обращения администратором."""

    status = forms.ChoiceField(
        label="Статус обращения",
        choices=ADMIN_STATUS_CHOICES,
        error_messages={"invalid_choice": "Выберите статус из списка."},
    )
