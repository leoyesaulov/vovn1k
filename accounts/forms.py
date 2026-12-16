"""Формы регистрации, входа и восстановления пароля с серверной проверкой (ЛР №3, табл. 1.1–1.2)."""
import re

from django import forms
from django.contrib.auth import authenticate, password_validation
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.utils import timezone

from .models import User, normalize_phone
from .throttle import THROTTLE_MESSAGE
from .validators import PASSWORD_MAX, PASSWORD_MIN

PASSWORD_MISMATCH = "Пароли не совпадают"

NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\- ]{1,49}$")


def validate_name(value, label):
    value = " ".join(value.split())
    if not NAME_RE.match(value):
        raise forms.ValidationError(f"{label}: от 2 до 50 символов, только буквы, пробел и дефис.")
    return value


def check_new_password(form, field, user):
    """
    Проверка нового пароля по правилам AUTH_PASSWORD_VALIDATORS.

    Одни и те же правила действуют при регистрации и при смене пароля по ссылке
    из письма: 8–32 символа, буква и цифра; не распространённый; не похож на e-mail и ФИО.
    """
    password = form.cleaned_data.get(field)
    if password:
        try:
            password_validation.validate_password(password, user)
        except forms.ValidationError as exc:
            form.add_error(field, exc)


class RegistrationForm(forms.Form):
    last_name = forms.CharField(label="Фамилия", max_length=50)
    first_name = forms.CharField(label="Имя", max_length=50)
    # Отчество необязательно, но проверяется по тем же правилам, что фамилия и имя
    middle_name = forms.CharField(label="Отчество", max_length=50, required=False)
    phone = forms.CharField(
        label="Телефон",
        max_length=18,
        widget=forms.TextInput(attrs={"data-mask": "phone", "placeholder": "+7 (___) ___-__-__", "inputmode": "tel"}),
    )
    email = forms.EmailField(label="E-mail", max_length=100, widget=forms.EmailInput(attrs={"placeholder": "name@domain.ru"}))
    password = forms.CharField(
        label="Пароль",
        min_length=PASSWORD_MIN,
        max_length=PASSWORD_MAX,
        widget=forms.PasswordInput(attrs={"data-password": "1", "autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Повтор пароля",
        max_length=PASSWORD_MAX,
        widget=forms.PasswordInput(attrs={"data-password": "1", "data-match": "id_password", "autocomplete": "new-password"}),
    )
    consent_pd = forms.BooleanField(
        label="Согласен на обработку персональных данных",
        error_messages={"required": "Без согласия на обработку персональных данных регистрация невозможна."},
    )

    def clean_last_name(self):
        return validate_name(self.cleaned_data["last_name"], "Фамилия")

    def clean_first_name(self):
        return validate_name(self.cleaned_data["first_name"], "Имя")

    def clean_middle_name(self):
        value = self.cleaned_data["middle_name"]
        return validate_name(value, "Отчество") if value else ""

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
        # Правила ЛР №3 (табл. 1.1) и проверки Django заданы в AUTH_PASSWORD_VALIDATORS
        candidate = User(
            email=data.get("email") or "",
            last_name=data.get("last_name") or "",
            first_name=data.get("first_name") or "",
            middle_name=data.get("middle_name") or "",
        )
        check_new_password(self, "password", candidate)
        if password and data.get("password2") and password != data["password2"]:
            self.add_error("password2", PASSWORD_MISMATCH)
        return data

    def save(self):
        data = self.cleaned_data
        return User.objects.create_user(
            email=data["email"],
            password=data["password"],
            last_name=data["last_name"],
            first_name=data["first_name"],
            middle_name=data["middle_name"],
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
    # Не отмечено — сессия заканчивается при закрытии браузера; отмечено — хранится 14 дней
    remember = forms.BooleanField(label="Запомнить меня", required=False)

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
            self.mark_invalid()
            raise forms.ValidationError(THROTTLE_MESSAGE, code="throttled")
        if self.errors:
            return data
        self.user = authenticate(self.request, username=data["login"], password=data["password"])
        if self.user is None:
            self.mark_invalid()
            raise forms.ValidationError(self.error_text)
        return data

    def mark_invalid(self):
        """Оба поля отмечаются как ошибочные и ссылаются на баннер ошибки (макет p03)."""
        for name in ("login", "password"):
            self.fields[name].widget.attrs.update({"aria-invalid": "true", "aria-describedby": "login-error"})


class PasswordResetRequestForm(PasswordResetForm):
    """Запрос ссылки для смены пароля. Ответ одинаков для известных и неизвестных адресов."""

    email = forms.EmailField(
        label="E-mail",
        max_length=100,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True, "placeholder": "name@domain.ru"}),
    )

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()


class SetNewPasswordForm(SetPasswordForm):
    """
    Новый пароль по ссылке из письма.

    Поля и проверки те же, что при регистрации: длина 8–32, AUTH_PASSWORD_VALIDATORS
    (check_new_password), совпадение полей. Пробелы по краям отбрасываются, как в формах
    регистрации и входа, — иначе пароль с пробелом нельзя было бы ввести при входе.
    """

    error_messages = {"password_mismatch": PASSWORD_MISMATCH}

    new_password1 = forms.CharField(
        label="Новый пароль",
        min_length=PASSWORD_MIN,
        max_length=PASSWORD_MAX,
        widget=forms.PasswordInput(attrs={"data-password": "1", "autocomplete": "new-password", "autofocus": True}),
    )
    new_password2 = forms.CharField(
        label="Повтор пароля",
        max_length=PASSWORD_MAX,
        widget=forms.PasswordInput(
            attrs={"data-password": "1", "data-match": "id_new_password1", "autocomplete": "new-password"}
        ),
    )

    def clean(self):
        # Ошибка сложности показывается у первого поля, ошибка совпадения — у второго (как при регистрации)
        self.validate_passwords("new_password1", "new_password2")
        check_new_password(self, "new_password1", self.user)
        return forms.Form.clean(self)
