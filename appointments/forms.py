"""
Формы записи на приём (ЛР №3, табл. 1.5) и переноса записи врачом (табл. 1.10).

Списки «Услуга» и «Время» зависят от выбранного врача и даты: на сервере
они строятся заново при каждом показе формы, а в браузере обновляются
сценарием через JSON (appointments:options). Проверка на сервере выполняется
всегда, независимо от браузера.
"""
from django import forms
from django.utils import timezone

from catalog.models import Doctor, Service
from core.utils import parse_pk
from schedule import services as schedule
from schedule.models import Slot

from .services import COMMENT_MAX

DATE_FORMATS = ["%Y-%m-%d", "%d.%m.%Y"]


class DoctorChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.user.short_name} — {obj.specialty.name}"


class ServiceChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        price = f"{int(obj.price):,}".replace(",", " ")
        return f"{obj.name} — {price} ₽"


def slot_choices(doctor, day, current_slot=None):
    """Варианты списка «Время»: свободные слоты врача на день и (при изменении) текущий слот записи."""
    if doctor is None or day is None:
        return []
    slots = list(schedule.free_slots(doctor, day))
    if (
        current_slot is not None
        and current_slot.doctor_id == doctor.pk
        and timezone.localtime(current_slot.start_at).date() == day
        and all(s.pk != current_slot.pk for s in slots)
    ):
        slots.append(current_slot)
        slots.sort(key=lambda s: s.start_at)
    return [(s.pk, timezone.localtime(s.start_at).strftime("%H:%M")) for s in slots]


class SlotPickMixin:
    """Общая логика полей «Дата» и «Время»."""

    def _raw(self, name):
        """Значение поля из отправленных данных или из начальных значений."""
        if self.is_bound:
            return self.data.get(self.add_prefix(name))
        value = self.initial.get(name)
        return getattr(value, "pk", value)

    def _resolve_date(self):
        value = self._raw("date")
        if hasattr(value, "year"):
            return value
        return schedule.parse_date(value)

    def _setup_slot_field(self, doctor, day):
        self.fields["slot"].widget.choices = [("", "Выберите время")] + slot_choices(doctor, day, self.current_slot)
        if doctor is not None and day is not None and len(self.fields["slot"].widget.choices) == 1:
            self.fields["slot"].widget.choices = [("", "Нет свободного времени")]
        today = schedule.today()
        self.fields["date"].widget.attrs.update(
            {"min": today.isoformat(), "max": schedule.horizon_date().isoformat()}
        )

    def clean_date(self):
        day = self.cleaned_data["date"]
        if day < schedule.today() or day > schedule.horizon_date():
            raise forms.ValidationError("Дата должна быть от сегодняшнего дня до +60 дней")
        return day

    def _clean_slot(self, cleaned, doctor):
        slot_id = cleaned.get("slot")
        day = cleaned.get("date")
        if slot_id is None or doctor is None or day is None:
            return
        slot = Slot.objects.select_related("doctor").filter(pk=slot_id, doctor=doctor).first()
        if slot is None:
            self.add_error("slot", "Выберите время из списка")
        elif timezone.localtime(slot.start_at).date() != day:
            self.add_error("slot", "Время не относится к выбранной дате")
        else:
            cleaned["slot_obj"] = slot


class BookingForm(SlotPickMixin, forms.Form):
    """Форма «Запись на приём»: врач, услуга, дата, время, комментарий."""

    doctor = DoctorChoiceField(
        label="Врач",
        queryset=Doctor.objects.select_related("user", "specialty").filter(user__is_active=True),
        empty_label="Выберите врача",
        error_messages={"required": "Выберите врача", "invalid_choice": "Выберите врача из списка"},
    )
    service = ServiceChoiceField(
        label="Услуга",
        queryset=Service.objects.none(),
        empty_label="Выберите услугу",
        error_messages={"required": "Выберите услугу", "invalid_choice": "Услуга недоступна у выбранного врача"},
    )
    date = forms.DateField(
        label="Дата",
        input_formats=DATE_FORMATS,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="ДД.ММ.ГГГГ, от сегодняшнего дня до +60 дней",
        error_messages={"required": "Укажите дату", "invalid": "Введите дату в формате ДД.ММ.ГГГГ"},
    )
    slot = forms.IntegerField(
        label="Время",
        widget=forms.Select(),
        help_text="Только свободное время выбранного дня",
        error_messages={"required": "Выберите время", "invalid": "Выберите время из списка"},
    )
    comment = forms.CharField(
        label="Комментарий",
        required=False,
        max_length=COMMENT_MAX,
        widget=forms.Textarea(attrs={"maxlength": COMMENT_MAX, "data-counter": "", "rows": 4,
                                     "placeholder": "Пожелания и жалобы (необязательно)"}),
        help_text=f"Необязательно, до {COMMENT_MAX} символов",
        error_messages={"max_length": f"Комментарий не должен превышать {COMMENT_MAX} символов"},
    )

    def __init__(self, *args, current_slot=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_slot = current_slot
        self.doctor_obj = self._resolve_doctor()
        self.day = self._resolve_date()
        if self.doctor_obj is not None:
            self.fields["service"].queryset = self.doctor_obj.services.all()
        self._setup_slot_field(self.doctor_obj, self.day)

    def _resolve_doctor(self):
        value = self._raw("doctor")
        if isinstance(value, Doctor):
            return value
        pk = parse_pk(value)
        if pk is None:
            return None
        return self.fields["doctor"].queryset.filter(pk=pk).first()

    def clean(self):
        cleaned = super().clean()
        self._clean_slot(cleaned, cleaned.get("doctor"))
        return cleaned


class RescheduleForm(SlotPickMixin, forms.Form):
    """Перенос записи врачом на другое своё свободное время (кнопка «Изменить»)."""

    date = forms.DateField(
        label="Дата",
        input_formats=DATE_FORMATS,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        error_messages={"required": "Укажите дату", "invalid": "Введите дату в формате ДД.ММ.ГГГГ"},
    )
    slot = forms.IntegerField(
        label="Время",
        widget=forms.Select(),
        help_text="Только ваше свободное время выбранного дня",
        error_messages={"required": "Выберите время", "invalid": "Выберите время из списка"},
    )

    def __init__(self, *args, doctor, current_slot=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.doctor_obj = doctor
        self.current_slot = current_slot
        self.day = self._resolve_date()
        self._setup_slot_field(doctor, self.day)

    def clean(self):
        cleaned = super().clean()
        self._clean_slot(cleaned, self.doctor_obj)
        return cleaned
