"""Панель системного администратора: справочники."""
from django.contrib import admin

from .models import Doctor, Service, Specialty

admin.site.register(Specialty)


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ["name", "price", "duration_min"]
    search_fields = ["name"]


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ["__str__", "specialty", "experience_years"]
    list_filter = ["specialty"]
    filter_horizontal = ["services"]
