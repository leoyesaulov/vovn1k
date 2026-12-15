"""Маршруты модуля записей."""
from django.urls import path

from . import views, views_admin

app_name = "appointments"

urlpatterns = [
    # Клиент
    path("my/", views.my, name="my"),
    path("new/", views.new, name="new"),
    path("<int:pk>/edit/", views.edit, name="edit"),
    path("<int:pk>/delete/", views.delete, name="delete"),
    path("<int:pk>/restore/", views.restore, name="restore"),
    # Данные для зависимых списков формы (врач → услуги, дата → время)
    path("options/", views.options, name="options"),
    # Врач
    path("doctor/", views.doctor_list, name="doctor_list"),
    path("doctor/<int:pk>/edit/", views.doctor_edit, name="doctor_edit"),
    path("doctor/<int:pk>/cancel/", views.doctor_cancel, name="doctor_cancel"),
    # Администратор
    path("manage/", views_admin.admin_list, name="admin_list"),
]
