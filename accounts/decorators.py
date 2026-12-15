"""Проверка роли пользователя в каждом представлении (РПЗ, п. 2.3.3)."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def role_required(*roles):
    """
    Пускает в представление только пользователей с указанными ролями.

    Гость перенаправляется на страницу входа и после авторизации
    возвращается обратно; пользователь с другой ролью получает 403.
    Пример: @role_required("client") или @role_required("doctor", "admin").
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.role not in roles:
                raise PermissionDenied("Раздел недоступен для вашей роли")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
