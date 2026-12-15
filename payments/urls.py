"""
Маршруты модуля оплаты.

Здесь же размещены действия администратора со страницы «Записи и оплаты»
(appointments:admin_list): добавление, изменение, удаление и восстановление
записи (представления appointments.views_admin) и операции с оплатой.
"""
from django.urls import path

from appointments import views_admin

from . import views

app_name = "payments"

urlpatterns = [
    # Клиент: страница «Оплата»
    path("<int:appointment_id>/pay/", views.pay, name="pay"),
    # Администратор: значок «Оплата» — «Отметить оплаченной», «Оформить возврат»
    path("admin/appointments/<int:appointment_id>/mark-paid/", views.admin_mark_paid, name="admin_mark_paid"),
    path("admin/payments/<int:payment_id>/refund/", views.admin_refund, name="admin_refund"),
    # Администратор: платёж «Требует проверки» — «Списание подтверждено» / «Не списано»
    path("admin/payments/<int:payment_id>/resolve/", views.admin_resolve, name="admin_resolve"),
    # Администратор: управление записями
    path("admin/appointments/new/", views_admin.appointment_new, name="admin_appointment_new"),
    path("admin/appointments/<int:pk>/edit/", views_admin.appointment_edit, name="admin_appointment_edit"),
    path("admin/appointments/<int:pk>/cancel/", views_admin.appointment_cancel, name="admin_appointment_cancel"),
    path("admin/appointments/<int:pk>/restore/", views_admin.appointment_restore, name="admin_appointment_restore"),
]
