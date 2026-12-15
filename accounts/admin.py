"""Панель системного администратора: учётные записи."""
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ["last_name", "first_name"]
    list_display = ["email", "last_name", "first_name", "phone", "role", "is_active"]
    list_filter = ["role", "is_active"]
    search_fields = ["email", "last_name", "first_name", "phone"]
    fieldsets = [
        (None, {"fields": ["email", "password"]}),
        ("Личные данные", {"fields": ["last_name", "first_name", "middle_name", "phone"]}),
        ("Роль и доступ", {"fields": ["role", "is_active", "is_staff", "is_superuser"]}),
        ("Согласие на обработку ПДн", {"fields": ["consent_pd", "consent_at"]}),
    ]
    add_fieldsets = [
        (None, {"fields": ["email", "last_name", "first_name", "phone", "role", "password1", "password2"]}),
    ]
