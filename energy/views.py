from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.db.models import Q, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import redirect, render
from django.utils import timezone

from .ai_service import AIAnalysisError, analyze_energy
from .calculations import (
    estimate_electricity_cost,
)
from .forms import ApplianceForm, EnergyReadingForm, SimulatedReadingForm
from .intelligence import (
    calculate_appliance_cost_analysis,
    generate_energy_recommendations,
    rank_appliances_by_daily_consumption,
)
from .models import Appliance, EnergyReading
from .simulation import generate_simulated_reading


def _dashboard_context(
    appliance_form=None,
    reading_form=None,
    simulated_reading_form=None,
    ai_analysis=None,
    ai_analysis_generated_at=None,
    ai_analysis_error=None,
):
    reading_totals = EnergyReading.objects.aggregate(
        total=Sum("energy_kwh"),
        manual=Sum(
            "energy_kwh",
            filter=Q(source=EnergyReading.Source.MANUAL),
        ),
        simulated=Sum(
            "energy_kwh",
            filter=Q(source=EnergyReading.Source.SIMULATED),
        ),
    )
    total_energy = reading_totals["total"] or 0
    manual_energy = reading_totals["manual"] or 0
    simulated_energy = reading_totals["simulated"] or 0
    tariff = getattr(settings, "WATTWISE_ELECTRICITY_TARIFF_PER_KWH", None)
    tariff_configured = (
        tariff is not None and str(tariff).strip() != ""
    )
    estimated_cost = (
        estimate_electricity_cost(total_energy, tariff)
        if tariff_configured
        else None
    )

    appliances = rank_appliances_by_daily_consumption(
        Appliance.objects.filter(is_active=True)
    )
    cost_analysis = calculate_appliance_cost_analysis(appliances, tariff)
    recommendations = generate_energy_recommendations(appliances)

    max_daily_consumption = max(
        (
            appliance.estimated_daily_consumption_kwh
            for appliance in appliances
        ),
        default=0,
    )
    for appliance in appliances:
        appliance.consumption_percent = (
            float(
                appliance.estimated_daily_consumption_kwh
                / max_daily_consumption
                * 100
            )
            if max_daily_consumption
            else 0
        )

    today = timezone.localdate()
    first_day = today - timedelta(days=6)
    current_timezone = timezone.get_current_timezone()
    start_datetime = timezone.make_aware(
        datetime.combine(first_day, time.min),
        current_timezone,
    )
    end_datetime = timezone.make_aware(
        datetime.combine(today + timedelta(days=1), time.min),
        current_timezone,
    )
    readings_by_day = (
        EnergyReading.objects.filter(
            recorded_at__gte=start_datetime,
            recorded_at__lt=end_datetime,
        )
        .annotate(day=TruncDate("recorded_at", tzinfo=current_timezone))
        .values("day", "source")
        .annotate(total=Sum("energy_kwh"))
    )
    history_by_day = {
        first_day + timedelta(days=offset): {"manual": 0.0, "simulated": 0.0}
        for offset in range(7)
    }
    for row in readings_by_day:
        if row["day"] in history_by_day:
            history_by_day[row["day"]][row["source"]] = float(row["total"])
    history = [
        {
            "label": day.strftime("%b %d"),
            "manual": values["manual"],
            "simulated": values["simulated"],
        }
        for day, values in history_by_day.items()
    ]

    context = {
        "total_energy": total_energy,
        "estimated_cost": estimated_cost,
        "manual_energy": manual_energy,
        "simulated_energy": simulated_energy,
        "tariff_configured": tariff_configured,
        "tariff_per_kwh": tariff,
        "appliance_count": Appliance.objects.count(),
        "recent_readings": EnergyReading.objects.select_related("appliance")[:10],
        "latest_reading": EnergyReading.objects.first(),
        "appliances": appliances,
        "energy_cost_analysis": cost_analysis,
        "energy_recommendations": recommendations,
        "history": history,
        "has_history": any(
            values["manual"] or values["simulated"]
            for values in history_by_day.values()
        ),
        "appliance_form": appliance_form or ApplianceForm(),
        "reading_form": reading_form or EnergyReadingForm(),
        "simulated_reading_form": simulated_reading_form or SimulatedReadingForm(),
        "ai_analysis": ai_analysis,
        "ai_analysis_generated_at": ai_analysis_generated_at,
        "ai_analysis_error": ai_analysis_error,
    }
    return context


def dashboard(request):
    return render(request, "energy/dashboard.html", _dashboard_context())


def analyze_energy_view(request):
    if request.method != "POST":
        return redirect("energy:dashboard")

    try:
        analysis = analyze_energy()
    except AIAnalysisError as error:
        return render(
            request,
            "energy/dashboard.html",
            _dashboard_context(ai_analysis_error=error.user_message),
            status=503,
        )

    return render(
        request,
        "energy/dashboard.html",
        _dashboard_context(
            ai_analysis=analysis,
            ai_analysis_generated_at=timezone.localtime(),
        ),
    )


def add_appliance(request):
    if request.method == "POST":
        form = ApplianceForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Appliance registered.")
            return redirect("energy:dashboard")
        messages.error(request, "Please correct the errors in the appliance form.")
    else:
        form = ApplianceForm()

    return render(request, "energy/dashboard.html", _dashboard_context(form))


def submit_energy_reading(request):
    if request.method != "POST":
        return redirect("energy:dashboard")

    form = EnergyReadingForm(request.POST)
    if form.is_valid():
        reading = form.save(commit=False)
        reading.source = EnergyReading.Source.MANUAL
        reading.save()
        messages.success(request, "Manual energy reading saved.")
        return redirect("energy:dashboard")

    messages.error(request, "The manual reading could not be saved. Check the fields below.")
    return render(
        request,
        "energy/dashboard.html",
        _dashboard_context(reading_form=form),
        status=400,
    )


def generate_simulated_reading_view(request):
    if request.method != "POST":
        return redirect("energy:dashboard")

    form = SimulatedReadingForm(request.POST)
    if form.is_valid():
        try:
            reading = generate_simulated_reading(form.cleaned_data["appliance"])
        except ValidationError as error:
            form.add_error("appliance", error)
        else:
            messages.success(
                request,
                f"Simulated reading {reading.device_id} generated and clearly marked simulated.",
            )
            return redirect("energy:dashboard")

    messages.error(request, "A simulated reading could not be generated.")
    return render(
        request,
        "energy/dashboard.html",
        _dashboard_context(simulated_reading_form=form),
        status=400,
    )
