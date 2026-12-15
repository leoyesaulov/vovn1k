"""Проверка сложности пароля по правилам ЛР №3 (табл. 1.1)."""
import re

from django.core.exceptions import ValidationError

PASSWORD_MIN, PASSWORD_MAX = 8, 32


class LengthAndCompositionValidator:
    """Пароль: 8–32 символа, минимум одна буква и одна цифра."""

    def validate(self, password, user=None):
        if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
            raise ValidationError(
                f"Пароль должен содержать от {PASSWORD_MIN} до {PASSWORD_MAX} символов.",
                code="password_length",
            )
        if not re.search(r"[A-Za-zА-Яа-яЁё]", password) or not re.search(r"\d", password):
            raise ValidationError(
                "Пароль должен содержать хотя бы одну букву и одну цифру.",
                code="password_composition",
            )

    def get_help_text(self):
        return "От 8 до 32 символов, минимум одна буква и одна цифра."
