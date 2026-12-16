from django.contrib import admin

from . import services
from .models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = [
        "external_id", "gateway_id", "appointment", "kind", "amount", "method_display", "status", "created_at",
    ]
    list_filter = ["status", "kind", "method"]
    search_fields = ["external_id", "gateway_id"]

    @admin.display(description="Способ оплаты", ordering="method")
    def method_display(self, obj):
        """Способ оплаты: «Банковская карта», «СБП» или «В кассе» (отмечено администратором)."""
        return "В кассе" if services.is_cash(obj) else obj.get_method_display()
