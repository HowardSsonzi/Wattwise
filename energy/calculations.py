from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


ONE_THOUSAND = Decimal("1000")
THIRTY_DAYS = Decimal("30")


def _as_decimal(value, label):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a valid number.") from exc


def calculate_daily_consumption_kwh(appliance):
    """Estimate daily kWh using rated power, quantity, and daily usage hours."""
    watts = _as_decimal(appliance.rated_power_watts, "Rated power")
    quantity = _as_decimal(appliance.quantity, "Quantity")
    hours = _as_decimal(appliance.average_daily_usage_hours, "Daily usage")
    return (watts * quantity * hours / ONE_THOUSAND).quantize(Decimal("0.000001"))


def calculate_monthly_consumption_kwh(appliance):
    """Estimate monthly kWh using a consistent 30-day month."""
    return (
        calculate_daily_consumption_kwh(appliance) * THIRTY_DAYS
    ).quantize(Decimal("0.000001"))


def estimate_electricity_cost(consumption_kwh, tariff_per_kwh=None):
    """Return an estimated cost; a tariff must be explicitly configured or passed."""
    consumption = _as_decimal(consumption_kwh, "Consumption")
    if consumption < 0:
        raise ValueError("Consumption cannot be negative.")

    configured_tariff = (
        tariff_per_kwh
        if tariff_per_kwh is not None
        else getattr(settings, "WATTWISE_ELECTRICITY_TARIFF_PER_KWH", None)
    )
    if configured_tariff is None:
        raise ImproperlyConfigured(
            "Set WATTWISE_ELECTRICITY_TARIFF_PER_KWH or pass a tariff_per_kwh "
            "to estimate electricity cost."
        )

    tariff = _as_decimal(configured_tariff, "Tariff")
    if tariff < 0:
        raise ValueError("Tariff cannot be negative.")
    return (consumption * tariff).quantize(Decimal("0.01"))
