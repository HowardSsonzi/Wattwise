from django.contrib import admin

from .models import Appliance, EnergyReading


@admin.register(Appliance)
class ApplianceAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "category",
        "rated_power_watts",
        "quantity",
        "average_daily_usage_hours",
        "is_active",
        "date_added",
    )
    list_filter = ("category", "is_active")
    search_fields = ("name",)


@admin.register(EnergyReading)
class EnergyReadingAdmin(admin.ModelAdmin):
    list_display = (
        "device_id",
        "appliance",
        "power",
        "simulated_duration_hours",
        "energy_kwh",
        "source",
        "recorded_at",
    )
    list_filter = ("source", "recorded_at")
    search_fields = ("device_id", "appliance__name")
    date_hierarchy = "recorded_at"
    autocomplete_fields = ("appliance",)
