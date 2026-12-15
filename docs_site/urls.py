"""Маршруты раздела «Документация»."""
from django.urls import path

from . import views

app_name = "docs_site"

urlpatterns = [
    path("", views.index, name="index"),
    path("<slug:slug>/", views.report, name="report"),
    path("<slug:slug>/download/", views.download, name="download"),
]
