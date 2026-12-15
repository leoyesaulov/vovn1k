from django.contrib import admin

from .models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["external_id", "gateway_id", "appointment", "kind", "amount", "status", "created_at"]
    list_filter = ["status", "kind"]
    search_fields = ["external_id", "gateway_id"]
