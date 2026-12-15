"""Модель пользователя системы (таблица users, РПЗ табл. 8)."""
import re

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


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
        email = self.normalize_email(email).lower()
        if extra.get("phone"):
            extra["phone"] = normalize_phone(extra["phone"]) or extra["phone"]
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
            ),
        ]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)

    @property
    def short_name(self):
        """Фамилия и инициалы: «Иванов И. И.»."""
        initials = " ".join(f"{p[0]}." for p in (self.first_name, self.middle_name) if p)
        return f"{self.last_name} {initials}".strip()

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
