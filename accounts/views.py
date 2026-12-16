"""Регистрация, вход, выход и восстановление пароля (операции 1–2 руководства пользователя)."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render, resolve_url
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from audit import services as audit

from . import throttle
from .forms import LoginForm, PasswordResetRequestForm, RegistrationForm, SetNewPasswordForm

# «Запомнить меня»: сессия хранится 14 дней; без отметки — до закрытия браузера
REMEMBER_ME_AGE = 60 * 60 * 24 * 14

# Раздел, который открывается после входа, по роли (ЛР №3, карта навигации, п. 2)
HOME_BY_ROLE = {
    "client": "appointments:my",
    "doctor": "schedule:my_schedule",
    "admin": "appointments:admin_list",
}


def home_url(user):
    return resolve_url(HOME_BY_ROLE.get(user.role, "catalog:doctors"))


def register(request):
    if request.user.is_authenticated:
        return redirect(home_url(request.user))
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        audit.log(user, "auth.register", user, request)
        messages.success(request, "Регистрация завершена. Войдите в систему.")
        return redirect("accounts:login")
    return render(request, "accounts/register.html", {"form": form})


def login_view(request):
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method != "POST":
        form = LoginForm(request)
        return render(request, "accounts/login.html", {"form": form, "next": next_url})

    # В журнал и в счётчик попыток попадает только нормализованный e-mail или телефон:
    # если в поле логина по ошибке введён пароль, он не сохранится в журнале
    login_key = throttle.normalize_login(request.POST.get("login"))
    logged_login = login_key or throttle.UNKNOWN_LOGIN
    throttled = throttle.is_throttled(login_key, audit.client_ip(request))
    form = LoginForm(request, request.POST, throttled=throttled)
    if form.is_valid():
        login(request, form.user)
        request.session.set_expiry(REMEMBER_ME_AGE if form.cleaned_data.get("remember") else 0)
        audit.log(form.user, "auth.login", form.user, request)
        safe = url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure())
        return redirect(next_url if safe and next_url else home_url(form.user))
    if throttled:
        audit.log(None, throttle.THROTTLED_ACTION, logged_login, request)
    else:
        audit.log(None, throttle.FAILED_ACTION, logged_login, request)
    return render(request, "accounts/login.html", {"form": form, "next": next_url})


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        audit.log(request.user, "auth.logout", request.user, request)
    logout(request)
    return redirect("catalog:doctors")


# --- Восстановление пароля (встроенные представления Django) ---------------


def reset_valid_hours():
    """Срок действия ссылки из письма в часах (PASSWORD_RESET_TIMEOUT)."""
    return max(1, settings.PASSWORD_RESET_TIMEOUT // 3600)


class PasswordResetView(auth_views.PasswordResetView):
    """
    Шаг 1: запрос ссылки на e-mail.

    Ответ одинаков для зарегистрированных и незарегистрированных адресов. Частота запросов
    ограничена (accounts.throttle): по IP — с сообщением, по адресу — незаметно.
    """

    form_class = PasswordResetRequestForm
    template_name = "accounts/password_reset_form.html"
    subject_template_name = "accounts/emails/password_reset_subject.txt"
    email_template_name = "accounts/emails/password_reset_email.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    def form_valid(self, form):
        ip = audit.client_ip(self.request)
        if throttle.reset_ip_throttled(ip):
            form.add_error(None, throttle.RESET_THROTTLE_MESSAGE)
            return self.form_invalid(form)
        email = form.cleaned_data["email"]
        if throttle.reset_email_throttled(email):
            audit.log(None, throttle.RESET_THROTTLED_ACTION, email, self.request)
            return redirect(self.get_success_url())
        audit.log(None, throttle.RESET_ACTION, email, self.request)
        self.extra_email_context = {"valid_hours": reset_valid_hours()}
        return super().form_valid(form)


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    """Шаг 2: «Проверьте почту»."""

    template_name = "accounts/password_reset_done.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["valid_hours"] = reset_valid_hours()
        return context


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Шаг 3: новый пароль по ссылке из письма. Ссылка одноразовая: после смены пароля токен недействителен."""

    form_class = SetNewPasswordForm
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")

    def form_valid(self, form):
        response = super().form_valid(form)
        audit.log(form.user, throttle.RESET_DONE_ACTION, form.user, self.request)
        return response


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    """Шаг 4: «Пароль изменён»."""

    template_name = "accounts/password_reset_complete.html"
