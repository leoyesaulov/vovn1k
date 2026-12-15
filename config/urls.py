"""Корневые маршруты системы «МедЛайн»."""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "МедЛайн — панель системного администратора"
admin.site.site_title = "МедЛайн"

urlpatterns = [
    path("", include("catalog.urls")),  # стартовая страница — «Врачи»
    path("accounts/", include("accounts.urls")),
    path("schedule/", include("schedule.urls")),
    path("appointments/", include("appointments.urls")),
    path("payments/", include("payments.urls")),
    path("support/", include("support.urls")),
    path("journal/", include("audit.urls")),
    path("docs/", include("docs_site.urls")),
    path("django-admin/", admin.site.urls),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler403 = "config.views.forbidden"
handler404 = "config.views.not_found"
