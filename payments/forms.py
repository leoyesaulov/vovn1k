"""
Форма страницы «Оплата» (ЛР №3, табл. 1.7; руководство пользователя, операция 6).

Проверки повторяются на сервере независимо от проверок в браузере.
Поля карты помечены autocomplete="off": браузер не предлагает сохранить номер и CVC.
По итогам юзабилити-тестирования (ЛР №6, TC-06) срок действия принимается
в формате ММ/ГГ и, для удобства, ММ/ГГГГ (приводится к ММ/ГГ), а в подсказке
и в тексте ошибки указывается ожидаемый формат (поле подсказывает его
заполнителем «ММ / ГГ», текст ошибки — фразой «Формат ММ/ГГ, например 12/30»).

Способ оплаты — «Банковская карта» или «СБП». При оплате через СБП поля карты
не обязательны и игнорируются: они не проверяются и не передаются шлюзу.
"""
import re

from django import forms
from django.utils import timezone

from .gateway import Card
from .models import Payment

EXPIRY_HINT = "Формат ММ/ГГ, например 12/30"
EXPIRY_RE = re.compile(r"^\s*(\d{1,2})\s*[/.\-\s]?\s*(\d{4}|\d{2})\s*$")
HOLDER_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]*$")
MAX_YEARS_AHEAD = 20
#: Поля карты: при оплате через СБП не проверяются и не передаются шлюзу
CARD_FIELDS = ("card_number", "expiry", "cvc", "holder")


def luhn_ok(number):
    """Проверка контрольной цифры номера карты по алгоритму Луна."""
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def parse_expiry(value, today=None):
    """
    Разбирает срок действия «ММ/ГГ» или «ММ/ГГГГ» и возвращает (месяц, год из 4 цифр).

    Карта действует до конца указанного месяца. Вызывает ValidationError
    с подсказкой формата, если срок указан неверно или истёк.
    """
    match = EXPIRY_RE.match(value or "")
    if not match:
        raise forms.ValidationError(f"Неверный срок действия. {EXPIRY_HINT}")
    month, year = int(match.group(1)), match.group(2)
    year = int(year) if len(year) == 4 else 2000 + int(year)
    if not 1 <= month <= 12:
        raise forms.ValidationError(f"Месяц должен быть от 01 до 12. {EXPIRY_HINT}")
    today = today or timezone.localdate()
    if (year, month) < (today.year, today.month):
        raise forms.ValidationError(f"Срок действия карты истёк. {EXPIRY_HINT}")
    if year > today.year + MAX_YEARS_AHEAD:
        raise forms.ValidationError(f"Неверный год срока действия. {EXPIRY_HINT}")
    return month, year


class PaymentForm(forms.Form):
    kind = forms.ChoiceField(
        label="Что оплачивается", choices=Payment.Kind.choices, initial=Payment.Kind.SERVICE,
        widget=forms.RadioSelect,
    )
    method = forms.ChoiceField(
        label="Способ оплаты", choices=Payment.Method.choices, initial=Payment.Method.CARD,
        required=False, widget=forms.RadioSelect(attrs={"data-method": ""}),
    )
    # Подсказки формата — заполнители полей (макет p09); текст ошибки повторяет формат
    card_number = forms.CharField(
        label="Номер карты",
        widget=forms.TextInput(attrs={
            "data-mask": "card", "inputmode": "numeric", "autocomplete": "off",
            "maxlength": "19", "placeholder": "0000 0000 0000 0000", "data-card": "",
        }),
    )
    expiry = forms.CharField(
        label="Срок действия",
        widget=forms.TextInput(attrs={
            "data-expiry": "", "inputmode": "numeric", "autocomplete": "off",
            "maxlength": "7", "placeholder": "ММ / ГГ", "aria-label": "Срок действия, формат ММ/ГГ",
        }),
    )
    cvc = forms.CharField(
        label="CVC",
        # data-password — значок «глаз» из app.js: показать или скрыть код
        widget=forms.PasswordInput(attrs={
            "data-mask": "digits", "inputmode": "numeric", "autocomplete": "off",
            "maxlength": "3", "pattern": r"\d{3}", "data-cvc": "", "data-password": "",
            "aria-label": "CVC, 3 цифры на обороте карты",
        }),
    )
    holder = forms.CharField(
        label="Держатель карты", required=False, max_length=50,
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": "IVAN IVANOV", "maxlength": "50"}),
    )
    operation_id = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, available_kinds=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.available_kinds = list(available_kinds or Payment.Kind.values)
        # Оплата через СБП: поля карты не обязательны, их значения отбрасываются
        self.is_sbp = self.is_bound and self.data.get("method") == Payment.Method.SBP
        if self.is_sbp:
            for name in CARD_FIELDS:
                self.fields[name].required = False

    def clean_method(self):
        return self.cleaned_data["method"] or Payment.Method.CARD

    def clean_kind(self):
        kind = self.cleaned_data["kind"]
        if kind not in self.available_kinds:
            raise forms.ValidationError(
                "Услуга уже оплачена" if kind == Payment.Kind.SERVICE else "Приём уже оплачен"
            )
        return kind

    def clean_card_number(self):
        if self.is_sbp:
            return ""
        number = re.sub(r"[\s\-]", "", self.cleaned_data["card_number"])
        # Только ASCII-цифры: str.isdigit() пропускает «²» и цифры других алфавитов
        if not re.fullmatch(r"[0-9]{16}", number):
            raise forms.ValidationError("Номер карты должен содержать 16 цифр")
        if not luhn_ok(number):
            raise forms.ValidationError("Неверный номер карты — проверьте цифры")
        return number

    def clean_expiry(self):
        if self.is_sbp:
            return ""
        month, year = parse_expiry(self.cleaned_data["expiry"])
        self.exp_month, self.exp_year = month, year
        return f"{month:02d}/{year % 100:02d}"

    def clean_cvc(self):
        if self.is_sbp:
            return ""
        cvc = self.cleaned_data["cvc"].strip()
        if not re.fullmatch(r"\d{3}", cvc):
            raise forms.ValidationError("CVC — 3 цифры на обороте карты")
        return cvc

    def clean_holder(self):
        if self.is_sbp:
            return ""
        holder = " ".join(self.cleaned_data["holder"].split()).upper()
        if holder and not HOLDER_RE.match(holder):
            raise forms.ValidationError("Имя держателя вводится латинскими буквами, как на карте")
        return holder

    def card(self):
        """Данные карты для передачи шлюзу (в БД не сохраняются); при оплате через СБП — None."""
        if self.is_sbp:
            return None
        data = self.cleaned_data
        return Card(
            number=data["card_number"], exp_month=self.exp_month, exp_year=self.exp_year,
            cvc=data["cvc"], holder=data["holder"],
        )
