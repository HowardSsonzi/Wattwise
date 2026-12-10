from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class Appliance(models.Model):
    class Category(models.TextChoices):
        LIGHTING = "lighting", "Lighting"
        COOLING = "cooling", "Cooling"
        COOKING = "cooking", "Cooking"
        ENTERTAINMENT = "entertainment", "Entertainment"
        COMPUTING = "computing", "Computing"
        OTHER = "other", "Other"

    name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices)
    rated_power_watts = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    quantity = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )
    average_daily_usage_hours = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(24)],
    )
    is_active = models.BooleanField(default=True)
    date_added = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["is_active", "category"]),
        ]

    def __str__(self):
        return self.name


class EnergyReading(models.Model):
    class Source(models.TextChoices):
        SIMULATED = "simulated", "Simulated"
        MANUAL = "manual", "Manual"

    device_id = models.CharField(max_length=100, db_index=True)
    appliance = models.ForeignKey(
        Appliance,
        on_delete=models.SET_NULL,
        related_name="readings",
        null=True,
        blank=True,
    )
    voltage = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(0)],
    )
    current = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(0)],
    )
    power = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(0)],
    )
    energy_kwh = models.DecimalField(
        max_digits=14,
        decimal_places=6,
        validators=[MinValueValidator(0)],
    )
    simulated_duration_hours = models.DecimalField(
        max_digits=7,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.0001"))],
        help_text=(
            "Assumed interval used to calculate simulated energy; "
            "not measured operating time."
        ),
    )
    source = models.CharField(max_length=10, choices=Source.choices)
    recorded_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-recorded_at"]
        indexes = [
            models.Index(fields=["source", "recorded_at"]),
        ]

    def clean(self):
        super().clean()
        if (
            self.source != self.Source.SIMULATED
            and self.simulated_duration_hours is not None
        ):
            raise ValidationError(
                {
                    "simulated_duration_hours": (
                        "Only simulated readings can have an assumed duration."
                    )
                }
            )

    def __str__(self):
        return f"{self.device_id} - {self.energy_kwh} kWh"
