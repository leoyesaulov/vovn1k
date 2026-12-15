"""Регистрация, вход и выход (операции 1–2 руководства пользователя)."""
from django.contrib import messages
from django.contrib.auth import login, logout
from django.shortcuts import redirect, render, resolve_url
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from audit import services as audit

from .forms import LoginForm, RegistrationForm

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
    form = LoginForm(request, request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            login(request, form.user)
            audit.log(form.user, "auth.login", form.user, request)
            safe = url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure())
            return redirect(next_url if safe and next_url else home_url(form.user))
        audit.log(None, "auth.login_failed", (request.POST.get("login") or "")[:100], request)
    return render(request, "accounts/login.html", {"form": form, "next": next_url})


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        audit.log(request.user, "auth.logout", request.user, request)
    logout(request)
    return redirect("catalog:doctors")
