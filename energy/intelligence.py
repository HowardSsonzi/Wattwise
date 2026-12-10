from decimal import Decimal

from .calculations import (
    calculate_daily_consumption_kwh,
    calculate_monthly_consumption_kwh,
    estimate_electricity_cost,
)


THIRTY_DAYS = Decimal("30")
ONE_HOUR = Decimal("1")
ONE_THOUSAND = Decimal("1000")


def rank_appliances_by_daily_consumption(appliances):
    """Return appliances ordered by modeled daily use, highest first."""
    ranked = list(appliances)
    for appliance in ranked:
        appliance.estimated_daily_consumption_kwh = (
            calculate_daily_consumption_kwh(appliance)
        )
        appliance.estimated_monthly_consumption_kwh = (
            calculate_monthly_consumption_kwh(appliance)
        )
    return sorted(
        ranked,
        key=lambda appliance: (
            -appliance.estimated_daily_consumption_kwh,
            appliance.name.casefold(),
        ),
    )


def calculate_appliance_cost_analysis(ranked_appliances, tariff_per_kwh=None):
    """Estimate appliance-based energy and cost without using meter readings."""
    appliances = list(ranked_appliances)
    tariff_configured = (
        tariff_per_kwh is not None and str(tariff_per_kwh).strip() != ""
    )

    if not appliances:
        return {
            "estimated_daily_consumption_kwh": None,
            "estimated_monthly_consumption_kwh": None,
            "estimated_daily_cost": None,
            "estimated_monthly_cost": None,
            "tariff_configured": tariff_configured,
            "unavailable_reason": (
                "Register at least one active appliance to estimate consumption "
                "and costs."
            ),
        }

    daily_consumption = sum(
        (
            appliance.estimated_daily_consumption_kwh
            for appliance in appliances
        ),
        Decimal("0"),
    )
    monthly_consumption = (
        daily_consumption * THIRTY_DAYS
    ).quantize(Decimal("0.000001"))

    if not tariff_configured:
        return {
            "estimated_daily_consumption_kwh": daily_consumption,
            "estimated_monthly_consumption_kwh": monthly_consumption,
            "estimated_daily_cost": None,
            "estimated_monthly_cost": None,
            "tariff_configured": False,
            "unavailable_reason": (
                "Configure WATTWISE_ELECTRICITY_TARIFF_PER_KWH to estimate costs. "
                "Consumption estimates are still available."
            ),
        }

    return {
        "estimated_daily_consumption_kwh": daily_consumption,
        "estimated_monthly_consumption_kwh": monthly_consumption,
        "estimated_daily_cost": estimate_electricity_cost(
            daily_consumption,
            tariff_per_kwh,
        ),
        "estimated_monthly_cost": estimate_electricity_cost(
            monthly_consumption,
            tariff_per_kwh,
        ),
        "tariff_configured": True,
        "unavailable_reason": None,
    }


def generate_energy_recommendations(ranked_appliances):
    """Build cautious, explainable recommendations from appliance inputs only."""
    appliances = list(ranked_appliances)
    if not appliances:
        return []

    largest_consumer = appliances[0]
    if largest_consumer.estimated_daily_consumption_kwh <= 0:
        return [
            {
                "title": "Check appliance usage inputs",
                "appliance": None,
                "explanation": (
                    "Active appliances currently have no reported daily usage, "
                    "so the estimates cannot identify a consumption-saving "
                    "opportunity. Check the recorded usage hours and ratings."
                ),
                "potential_saving_kwh": None,
            }
        ]

    recommendations = [
        {
            "title": f"Review {largest_consumer.name}, the largest estimated user",
            "appliance": largest_consumer,
            "explanation": (
                f"Rated power, quantity, and reported usage imply "
                f"{largest_consumer.estimated_daily_consumption_kwh:.3f} kWh/day, "
                "the highest modeled daily use among active appliances. "
                "Check whether its reported operating hours reflect actual need. "
                "This is an estimate, not a measured reading."
            ),
            "potential_saving_kwh": None,
        }
    ]

    longest_use = max(
        appliances,
        key=lambda appliance: appliance.average_daily_usage_hours,
    )
    reported_hours = Decimal(longest_use.average_daily_usage_hours)
    if reported_hours > 0:
        reduction_hours = min(reported_hours, ONE_HOUR)
        potential_saving = (
            Decimal(longest_use.rated_power_watts)
            * longest_use.quantity
            * reduction_hours
            / ONE_THOUSAND
        ).quantize(Decimal("0.000001"))
        recommendations.append(
            {
                "title": f"Review avoidable operating time for {longest_use.name}",
                "appliance": longest_use,
                "explanation": (
                    f"It has the highest reported daily usage at "
                    f"{reported_hours:.2f} hours. If up to "
                    f"{reduction_hours:.2f} hour(s) of use can safely be avoided, "
                    "the rated-power model suggests the following daily reduction. "
                    "Actual savings depend on use and operating conditions."
                ),
                "potential_saving_kwh": potential_saving,
            }
        )

    return recommendations
