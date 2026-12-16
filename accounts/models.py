"""Модель пользователя системы (таблица users, РПЗ табл. 8)."""
import re

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

PHONE_FORMAT_ERROR = "Введите телефон в формате +7 (XXX) XXX-XX-XX."
CONSENT_REQUIRED_ERROR = "Для клиента обязательно согласие на обработку персональных данных."
EMAIL_TAKEN_ERROR = "Пользователь с таким e-mail уже существует."


def normalize_phone(value):
    """
    Приводит телефон к виду +7XXXXXXXXXX.

    Принимает ввод с маской «+7 (XXX) XXX-XX-XX», а также 8XXXXXXXXXX.
    Возвращает пустую строку, если номер некорректен.
    """
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    if len(digits) != 10:
        return ""
    return "+7" + digits


def format_phone(value):
    """Форматирует телефон +7XXXXXXXXXX в вид +7 (XXX) XXX-XX-XX."""
    if not value or len(value) != 12:
        return value or ""
    d = value[2:]
    return f"+7 ({d[:3]}) {d[3:6]}-{d[6:8]}-{d[8:]}"


class UserManager(BaseUserManager):
    """Менеджер учётных записей: создание клиентов, врачей и администраторов."""

    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("Не указан e-mail")
        # E-mail и телефон дополнительно приводятся к единому виду в User.save()
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        # Системный администратор получает роль администратора клиники
        extra.setdefault("role", User.Role.ADMIN)
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """Учётная запись: ФИО, телефон, e-mail, хэш пароля, роль, согласие на обработку ПДн."""

    class Role(models.TextChoices):
        CLIENT = "client", "Клиент"
        DOCTOR = "doctor", "Врач"
        ADMIN = "admin", "Администратор"

    last_name = models.CharField("Фамилия", max_length=50)
    first_name = models.CharField("Имя", max_length=50)
    middle_name = models.CharField("Отчество", max_length=50, blank=True)
    phone = models.CharField("Телефон", max_length=12, unique=True, null=True, blank=True)
    email = models.EmailField("E-mail", max_length=100, unique=True)
    role = models.CharField("Роль", max_length=10, choices=Role.choices, default=Role.CLIENT)
    consent_pd = models.BooleanField("Согласие на обработку ПДн", default=False)
    consent_at = models.DateTimeField("Дата согласия", null=True, blank=True)
    is_active = models.BooleanField("Активен", default=True)
    is_staff = models.BooleanField("Доступ к панели Django", default=False)
    date_joined = models.DateTimeField("Дата регистрации", default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["last_name", "first_name"]

    class Meta:
        verbose_name = "пользователь"
        verbose_name_plural = "пользователи"
        constraints = [
            # Согласие на обработку ПДн обязательно для клиента (ФТ-2)
            models.CheckConstraint(
                condition=~models.Q(role="client") | models.Q(consent_pd=True),
                name="client_must_consent_pd",
                violation_error_message=CONSENT_REQUIRED_ERROR,
            ),
            # E-mail уникален без учёта регистра: Ivanov@… и ivanov@… — одна учётная запись
            models.UniqueConstraint(
                Lower("email"),
                name="user_email_ci_unique",
                violation_error_message=EMAIL_TAKEN_ERROR,
            ),
        ]

    def __str__(self):
        return self.full_name

    def _normalize(self):
        """Единый вид e-mail (нижний регистр) и телефона (+7XXXXXXXXXX, пустой — NULL)."""
        self.email = (self.email or "").strip().lower()
        if self.phone is not None:
            phone = self.phone.strip()
            self.phone = (normalize_phone(phone) or phone) if phone else None
        if self.consent_pd and self.consent_at is None:
            self.consent_at = timezone.now()

    def clean_fields(self, exclude=None):
        # Телефон приводится к виду +7XXXXXXXXXX до проверки длины поля (12 символов),
        # поэтому ввод с маской «+7 (900) 111-22-33» принимается
        errors = {}
        if self.phone is not None and not (exclude and "phone" in exclude):
            raw = self.phone.strip()
            if not raw:
                self.phone = None
            elif normalize_phone(raw):
                self.phone = normalize_phone(raw)
            else:
                errors["phone"] = [PHONE_FORMAT_ERROR]
                exclude = {*(exclude or ()), "phone"}
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as exc:
            errors = exc.update_error_dict(errors)
        if errors:
            raise ValidationError(errors)

    def clean(self):
        """
        Проверка при сохранении через формы (в том числе панель Django):
        ошибки показываются у полей формы, а не превращаются в ошибку БД (500).
        """
        super().clean()
        self._normalize()
        errors = {}
        if self.email and User.objects.filter(email__iexact=self.email).exclude(pk=self.pk).exists():
            errors["email"] = EMAIL_TAKEN_ERROR
        if self.role == self.Role.CLIENT and not self.consent_pd:
            errors["consent_pd"] = CONSENT_REQUIRED_ERROR
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self._normalize()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "consent_pd" in update_fields:
            kwargs["update_fields"] = {*update_fields, "consent_at"}
        super().save(*args, **kwargs)

    @property
    def full_name(self):
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)

    @property
    def short_name(self):
        """Фамилия и инициалы: «Иванов И. И.»."""
        initials = " ".join(f"{p[0]}." for p in (self.first_name, self.middle_name) if p)
        return f"{self.last_name} {initials}".strip()

    @property
    def initials(self):
        """Две буквы для аватара в шапке: «ИП» (фамилия + имя)."""
        return (self.last_name[:1] + self.first_name[:1]).upper() or self.email[:1].upper()

    @property
    def phone_display(self):
        return format_phone(self.phone)

    @property
    def is_client(self):
        return self.role == self.Role.CLIENT

    @property
    def is_doctor(self):
        return self.role == self.Role.DOCTOR

    @property
    def is_clinic_admin(self):
        return self.role == self.Role.ADMIN
