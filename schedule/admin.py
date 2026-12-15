from django.contrib import admin

from .models import Slot


@admin.register(Slot)
class SlotAdmin(admin.ModelAdmin):
    list_display = ["doctor", "start_at", "is_open"]
    list_filter = ["is_open", "doctor"]
    date_hierarchy = "start_at"
