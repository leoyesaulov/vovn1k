"""Вход по e-mail или телефону и паролю (ФТ-3)."""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .models import normalize_phone


class EmailOrPhoneBackend(ModelBackend):
    """Определяет вид логина: если есть «@» — e-mail, иначе телефон."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        login = (username or kwargs.get("email") or "").strip()
        if not login or password is None:
            return None
        if "@" in login:
            lookup = {"email__iexact": login}
        else:
            phone = normalize_phone(login)
            if not phone:
                return None
            lookup = {"phone": phone}
        try:
            user = User.objects.get(**lookup)
        except (User.DoesNotExist, User.MultipleObjectsReturned):
            # Нет учётной записи или логин неоднозначен (e-mail, различающиеся только
            # регистром, в данных до миграции 0002) — вход не выполняется, но без ошибки 500.
            # Хэширование выравнивает время ответа, чтобы оно не выдавало наличие учётной записи.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
