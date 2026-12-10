import random
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils.text import slugify

from .models import Appliance, EnergyReading


MIN_SIMULATED_DURATION_HOURS = Decimal("0.25")
MAX_SIMULATED_DURATION_HOURS = Decimal("2.0")
WATT_HOURS_PER_KILOWATT_HOUR = Decimal("1000")


def generate_simulated_reading(appliance=None):
    """Create one simulated reading for an assumed 0.25-to-2-hour interval."""
    if appliance is not None:
        if not isinstance(appliance, Appliance) or not appliance.is_active:
            raise ValidationError("Choose an active appliance for a simulated reading.")
        rated_power = Decimal(appliance.rated_power_watts) * appliance.quantity
        power = rated_power * Decimal(str(random.uniform(0.75, 1.05)))
        device_name = slugify(appliance.name)[:60] or "appliance"
    else:
        power = Decimal(str(random.uniform(30, 1500)))
        device_name = "meter"

    voltage = Decimal(str(random.uniform(220, 240))).quantize(Decimal("0.001"))
    power = power.quantize(Decimal("0.001"))
    current = (power / voltage).quantize(Decimal("0.001"))
    duration_hours = Decimal(
        str(
            random.uniform(
                float(MIN_SIMULATED_DURATION_HOURS),
                float(MAX_SIMULATED_DURATION_HOURS),
            )
        )
    ).quantize(Decimal("0.0001"))
    energy_kwh = (power * duration_hours / WATT_HOURS_PER_KILOWATT_HOUR).quantize(
        Decimal("0.000001")
    )

    reading = EnergyReading(
        device_id=f"sim-{device_name}-{uuid.uuid4().hex[:8]}",
        appliance=appliance,
        voltage=voltage,
        current=current,
        power=power,
        energy_kwh=energy_kwh,
        simulated_duration_hours=duration_hours,
        source=EnergyReading.Source.SIMULATED,
    )
    reading.full_clean()
    reading.save()
    return reading
