"""Маршруты модуля."""
from django.urls import path

from . import views

app_name = "schedule"

urlpatterns = [
    path("doctor/<int:doctor_id>/", views.doctor_schedule, name="doctor_schedule"),
    path("my/", views.my_schedule, name="my_schedule"),
]
