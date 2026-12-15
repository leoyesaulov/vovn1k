"""Маршруты модуля поддержки."""
from django.urls import path

from . import views

app_name = "support"

urlpatterns = [
    path("", views.client, name="client"),
    path("<int:pk>/close/", views.client_close, name="client_close"),
    path("manage/", views.admin, name="admin"),
    path("manage/<int:pk>/answer/", views.admin_answer, name="admin_answer"),
    path("manage/<int:pk>/status/", views.admin_status, name="admin_status"),
]
