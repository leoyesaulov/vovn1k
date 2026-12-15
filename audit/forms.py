"""Фильтры журнала событий."""
from django import forms

from .labels import action_choices


class JournalFilterForm(forms.Form):
    """Отбор событий: действие, пользователь, период."""

    action = forms.ChoiceField(label="Действие", required=False)
    q = forms.CharField(
        label="Пользователь",
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"type": "search", "placeholder": "Фамилия, e-mail или телефон"}),
    )
    date_from = forms.DateField(label="С даты", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    date_to = forms.DateField(label="По дату", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, *args, extra_codes=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["action"].choices = action_choices(extra_codes)

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "Дата окончания периода раньше даты начала.")
        return data
