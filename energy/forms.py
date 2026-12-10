from django import forms

from .models import Appliance, EnergyReading


class ApplianceForm(forms.ModelForm):
    class Meta:
        model = Appliance
        fields = [
            "name",
            "category",
            "rated_power_watts",
            "quantity",
            "average_daily_usage_hours",
            "is_active",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "rated_power_watts": forms.NumberInput(
                attrs={"class": "form-control", "min": "0.01", "step": "0.01"}
            ),
            "quantity": forms.NumberInput(
                attrs={"class": "form-control", "min": "1", "step": "1"}
            ),
            "average_daily_usage_hours": forms.NumberInput(
                attrs={"class": "form-control", "min": "0", "max": "24", "step": "0.01"}
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class EnergyReadingForm(forms.ModelForm):
    class Meta:
        model = EnergyReading
        fields = [
            "device_id",
            "appliance",
            "voltage",
            "current",
            "power",
            "energy_kwh",
        ]
        widgets = {
            "device_id": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "e.g. meter-room-1"}
            ),
            "appliance": forms.Select(attrs={"class": "form-select"}),
            "voltage": forms.NumberInput(
                attrs={"class": "form-control", "min": "0", "step": "0.001"}
            ),
            "current": forms.NumberInput(
                attrs={"class": "form-control", "min": "0", "step": "0.001"}
            ),
            "power": forms.NumberInput(
                attrs={"class": "form-control", "min": "0", "step": "0.001"}
            ),
            "energy_kwh": forms.NumberInput(
                attrs={"class": "form-control", "min": "0", "step": "0.000001"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["appliance"].queryset = Appliance.objects.filter(is_active=True)
        self.fields["appliance"].required = False


class SimulatedReadingForm(forms.Form):
    appliance = forms.ModelChoiceField(
        queryset=Appliance.objects.filter(is_active=True),
        required=False,
        label="Appliance (optional)",
        help_text="When selected, simulated power is based on this appliance's rated power.",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
