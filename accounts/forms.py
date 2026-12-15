"""Формы регистрации и входа с серверной проверкой (ЛР №3, табл. 1.1–1.2)."""
import re

from django import forms
from django.contrib.auth import authenticate, password_validation
from django.utils import timezone

from .models import User, normalize_phone
from .throttle import THROTTLE_MESSAGE

NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\- ]{1,49}$")


def validate_name(value, label):
    value = " ".join(value.split())
    if not NAME_RE.match(value):
        raise forms.ValidationError(f"{label}: от 2 до 50 символов, только буквы, пробел и дефис.")
    return value


class RegistrationForm(forms.Form):
    last_name = forms.CharField(label="Фамилия", max_length=50)
    first_name = forms.CharField(label="Имя", max_length=50)
    phone = forms.CharField(
        label="Телефон",
        max_length=18,
        widget=forms.TextInput(attrs={"data-mask": "phone", "placeholder": "+7 (___) ___-__-__", "inputmode": "tel"}),
    )
    email = forms.EmailField(label="E-mail", max_length=100, widget=forms.EmailInput(attrs={"placeholder": "name@domain.ru"}))
    password = forms.CharField(
        label="Пароль", min_length=8, max_length=32, widget=forms.PasswordInput(attrs={"data-password": "1"})
    )
    password2 = forms.CharField(
        label="Повтор пароля", max_length=32, widget=forms.PasswordInput(attrs={"data-password": "1", "data-match": "id_password"})
    )
    consent_pd = forms.BooleanField(
        label="Даю согласие на обработку персональных данных",
        error_messages={"required": "Без согласия на обработку персональных данных регистрация невозможна."},
    )

    def clean_last_name(self):
        return validate_name(self.cleaned_data["last_name"], "Фамилия")

    def clean_first_name(self):
        return validate_name(self.cleaned_data["first_name"], "Имя")

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if not phone:
            raise forms.ValidationError("Введите телефон в формате +7 (XXX) XXX-XX-XX.")
        if User.objects.filter(phone=phone).exists():
            raise forms.ValidationError("Этот телефон уже зарегистрирован.")
        return phone

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Этот e-mail уже зарегистрирован.")
        return email

    def clean(self):
        data = super().clean()
        password = data.get("password")
        if password:
            # Правила ЛР №3 (табл. 1.1) и проверки Django заданы в AUTH_PASSWORD_VALIDATORS:
            # 8–32 символа, буква и цифра; не распространённый; не похож на e-mail и ФИО
            candidate = User(
                email=data.get("email") or "",
                last_name=data.get("last_name") or "",
                first_name=data.get("first_name") or "",
            )
            try:
                password_validation.validate_password(password, candidate)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        if password and data.get("password2") and password != data["password2"]:
            self.add_error("password2", "Пароли не совпадают")
        return data

    def save(self):
        data = self.cleaned_data
        return User.objects.create_user(
            email=data["email"],
            password=data["password"],
            last_name=data["last_name"],
            first_name=data["first_name"],
            phone=data["phone"],
            role=User.Role.CLIENT,
            consent_pd=True,
            consent_at=timezone.now(),
        )


class LoginForm(forms.Form):
    login = forms.CharField(
        label="E-mail или телефон", max_length=100, widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True})
    )
    password = forms.CharField(
        label="Пароль", max_length=32, widget=forms.PasswordInput(attrs={"data-password": "1", "autocomplete": "current-password"})
    )

    error_text = "Неверный логин или пароль"

    def __init__(self, request=None, *args, throttled=False, **kwargs):
        self.request = request
        self.user = None
        # Лимит неудачных попыток превышен — пароль не проверяется (accounts.throttle)
        self.throttled = throttled
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        if self.throttled:
            self.error_text = THROTTLE_MESSAGE
            raise forms.ValidationError(THROTTLE_MESSAGE, code="throttled")
        if self.errors:
            return data
        self.user = authenticate(self.request, username=data["login"], password=data["password"])
        if self.user is None:
            raise forms.ValidationError(self.error_text)
        return data
