from datetime import datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from config.settings import _database_configuration, _read_electricity_tariff
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from google.genai.errors import APIError
import httpx

from .ai_service import (
    AIConfigurationError,
    AIProviderError,
    AIQuotaError,
    AIResponseError,
    analyze_energy,
    build_analysis_context,
)
from .calculations import (
    calculate_daily_consumption_kwh,
    calculate_monthly_consumption_kwh,
    estimate_electricity_cost,
)
from .forms import EnergyReadingForm
from .intelligence import (
    calculate_appliance_cost_analysis,
    generate_energy_recommendations,
    rank_appliances_by_daily_consumption,
)
from .models import Appliance, EnergyReading
from .simulation import generate_simulated_reading


TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}


class ElectricityTariffConfigurationTests(SimpleTestCase):
    def test_environment_tariff_is_loaded_as_a_decimal(self):
        with patch.dict(
            "os.environ",
            {"WATTWISE_ELECTRICITY_TARIFF_PER_KWH": "562.1"},
        ):
            tariff = _read_electricity_tariff()

        self.assertEqual(tariff, Decimal("562.1"))
        self.assertIsInstance(tariff, Decimal)

    def test_blank_environment_tariff_remains_unconfigured(self):
        with patch.dict(
            "os.environ",
            {"WATTWISE_ELECTRICITY_TARIFF_PER_KWH": ""},
        ):
            self.assertIsNone(_read_electricity_tariff())


class DatabaseConfigurationTests(SimpleTestCase):
    def test_database_url_configures_postgresql(self):
        with patch.dict(
            "os.environ",
            {"DATABASE_URL": "postgresql://user:password@localhost:5432/wattwise"},
        ):
            database = _database_configuration()

        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(database["NAME"], "wattwise")
        self.assertEqual(database["CONN_MAX_AGE"], 600)
        self.assertTrue(database["CONN_HEALTH_CHECKS"])

    def test_vercel_uses_short_lived_postgresql_connections(self):
        with (
            patch("config.settings.IS_VERCEL_DEPLOYMENT", True),
            patch.dict(
                "os.environ",
                {"DATABASE_URL": "postgresql://user:password@localhost:5432/wattwise"},
            ),
        ):
            database = _database_configuration()

        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(database["CONN_MAX_AGE"], 0)

    def test_vercel_requires_a_persistent_database_url(self):
        with (
            patch("config.settings.IS_VERCEL_DEPLOYMENT", True),
            patch.dict("os.environ", {"DATABASE_URL": ""}),
        ):
            with self.assertRaises(ImproperlyConfigured):
                _database_configuration()

    def test_missing_database_url_keeps_the_local_sqlite_database(self):
        with patch.dict("os.environ", {"DATABASE_URL": ""}):
            database = _database_configuration()

        self.assertEqual(database["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(database["NAME"].name, "db.sqlite3")


class ApplianceCalculationTests(TestCase):
    def setUp(self):
        self.appliance = Appliance(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=2,
            average_daily_usage_hours=Decimal("8"),
        )

    def test_daily_and_monthly_consumption_include_quantity(self):
        self.assertEqual(
            calculate_daily_consumption_kwh(self.appliance),
            Decimal("0.800000"),
        )
        self.assertEqual(
            calculate_monthly_consumption_kwh(self.appliance),
            Decimal("24.000000"),
        )

    def test_electricity_cost_uses_passed_tariff(self):
        self.assertEqual(
            estimate_electricity_cost(Decimal("12.5"), Decimal("250")),
            Decimal("3125.00"),
        )

    def test_q4_commercial_tariff_calculates_cost_correctly(self):
        self.assertEqual(
            estimate_electricity_cost(
                Decimal("2.5"),
                Decimal("562.1"),
            ),
            Decimal("1405.25"),
        )

    @override_settings(WATTWISE_ELECTRICITY_TARIFF_PER_KWH=None)
    def test_electricity_cost_requires_configured_tariff(self):
        with self.assertRaises(ImproperlyConfigured):
            estimate_electricity_cost(Decimal("1"))

    def test_negative_consumption_is_rejected(self):
        with self.assertRaises(ValueError):
            estimate_electricity_cost(Decimal("-1"), Decimal("250"))


class EnergyIntelligenceTests(TestCase):
    def make_appliance(self, name, watts, quantity, hours):
        return Appliance(
            name=name,
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal(watts),
            quantity=quantity,
            average_daily_usage_hours=Decimal(hours),
        )

    def test_ranking_orders_appliances_by_estimated_daily_consumption(self):
        appliances = [
            self.make_appliance("Desk fan", "50", 2, "8"),
            self.make_appliance("Kettle", "1500", 1, "1"),
        ]

        ranked = rank_appliances_by_daily_consumption(appliances)

        self.assertEqual([appliance.name for appliance in ranked], ["Kettle", "Desk fan"])
        self.assertEqual(
            ranked[0].estimated_daily_consumption_kwh,
            Decimal("1.500000"),
        )
        self.assertEqual(
            ranked[1].estimated_daily_consumption_kwh,
            Decimal("0.800000"),
        )

    def test_daily_and_monthly_costs_use_configured_tariff(self):
        ranked = rank_appliances_by_daily_consumption(
            [
                self.make_appliance("Desk fan", "50", 2, "8"),
                self.make_appliance("Kettle", "1500", 1, "1"),
            ]
        )

        analysis = calculate_appliance_cost_analysis(ranked, Decimal("250"))

        self.assertEqual(
            analysis["estimated_daily_consumption_kwh"],
            Decimal("2.300000"),
        )
        self.assertEqual(
            analysis["estimated_monthly_consumption_kwh"],
            Decimal("69.000000"),
        )
        self.assertEqual(analysis["estimated_daily_cost"], Decimal("575.00"))
        self.assertEqual(analysis["estimated_monthly_cost"], Decimal("17250.00"))

    def test_q4_commercial_tariff_calculates_appliance_costs(self):
        ranked = rank_appliances_by_daily_consumption(
            [self.make_appliance("Desk fan", "50", 2, "8")]
        )

        analysis = calculate_appliance_cost_analysis(ranked, Decimal("562.1"))

        self.assertEqual(analysis["estimated_daily_cost"], Decimal("449.68"))
        self.assertEqual(
            analysis["estimated_monthly_cost"],
            Decimal("13490.40"),
        )

    def test_missing_tariff_keeps_energy_estimate_and_explains_missing_cost(self):
        ranked = rank_appliances_by_daily_consumption(
            [self.make_appliance("Desk fan", "50", 1, "8")]
        )

        analysis = calculate_appliance_cost_analysis(ranked)

        self.assertEqual(
            analysis["estimated_daily_consumption_kwh"],
            Decimal("0.400000"),
        )
        self.assertIsNone(analysis["estimated_daily_cost"])
        self.assertIn("Configure", analysis["unavailable_reason"])

    def test_missing_appliance_data_prevents_cost_estimate_even_with_tariff(self):
        analysis = calculate_appliance_cost_analysis([], Decimal("250"))

        self.assertIsNone(analysis["estimated_daily_consumption_kwh"])
        self.assertIsNone(analysis["estimated_monthly_cost"])
        self.assertIn("active appliance", analysis["unavailable_reason"])

    def test_recommendations_explain_largest_consumer_and_usage_scenario(self):
        ranked = rank_appliances_by_daily_consumption(
            [
                self.make_appliance("Desk fan", "50", 1, "8"),
                self.make_appliance("Kettle", "1500", 1, "1"),
            ]
        )

        recommendations = generate_energy_recommendations(ranked)

        self.assertEqual(len(recommendations), 2)
        self.assertIn("Kettle", recommendations[0]["title"])
        self.assertIn("estimate", recommendations[0]["explanation"])
        self.assertIn("Desk fan", recommendations[1]["title"])
        self.assertEqual(
            recommendations[1]["potential_saving_kwh"],
            Decimal("0.050000"),
        )
        self.assertIn("If up to", recommendations[1]["explanation"])

    def test_recommendations_handle_no_usage_data(self):
        ranked = rank_appliances_by_daily_consumption(
            [self.make_appliance("Unused fan", "50", 1, "0")]
        )

        recommendations = generate_energy_recommendations(ranked)

        self.assertEqual(len(recommendations), 1)
        self.assertIsNone(recommendations[0]["potential_saving_kwh"])
        self.assertIn("Check", recommendations[0]["title"])


class EnergyModelTests(TestCase):
    def test_appliance_rejects_usage_over_24_hours(self):
        appliance = Appliance(
            name="Invalid appliance",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("10"),
            quantity=1,
            average_daily_usage_hours=Decimal("24.01"),
        )
        with self.assertRaises(ValidationError):
            appliance.full_clean()

    def test_reading_can_be_linked_to_appliance_and_source_is_required(self):
        appliance = Appliance.objects.create(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=1,
            average_daily_usage_hours=Decimal("8"),
        )
        reading = EnergyReading.objects.create(
            device_id="meter-1",
            appliance=appliance,
            voltage=Decimal("230"),
            current=Decimal("0.2"),
            power=Decimal("46"),
            energy_kwh=Decimal("0.046"),
            source=EnergyReading.Source.MANUAL,
        )

        self.assertEqual(reading.appliance, appliance)
        self.assertEqual(appliance.readings.count(), 1)

    def test_deleting_appliance_preserves_reading_and_clears_relation(self):
        appliance = Appliance.objects.create(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=1,
            average_daily_usage_hours=Decimal("8"),
        )
        reading = EnergyReading.objects.create(
            device_id="meter-1",
            appliance=appliance,
            voltage=Decimal("230"),
            current=Decimal("0.2"),
            power=Decimal("46"),
            energy_kwh=Decimal("0.046"),
            source=EnergyReading.Source.MANUAL,
        )

        appliance.delete()

        reading.refresh_from_db()
        self.assertIsNone(reading.appliance)


@override_settings(STORAGES=TEST_STORAGES)
class EnergyDashboardTests(TestCase):
    @override_settings(WATTWISE_ELECTRICITY_TARIFF_PER_KWH=None)
    def test_dashboard_shows_missing_tariff_without_inventing_a_cost(self):
        response = self.client.get(reverse("energy:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tariff not configured")
        self.assertIsNone(response.context["estimated_cost"])

    def test_dashboard_estimates_cost_using_configured_tariff(self):
        EnergyReading.objects.create(
            device_id="meter-1",
            voltage=Decimal("230"),
            current=Decimal("0.2"),
            power=Decimal("46"),
            energy_kwh=Decimal("2.500000"),
            source=EnergyReading.Source.MANUAL,
        )

        with override_settings(WATTWISE_ELECTRICITY_TARIFF_PER_KWH="250"):
            response = self.client.get(reverse("energy:dashboard"))

        self.assertEqual(response.context["estimated_cost"], Decimal("625.00"))

    def test_dashboard_labels_q4_rate_and_calculates_recorded_cost(self):
        EnergyReading.objects.create(
            device_id="meter-1",
            voltage=Decimal("230"),
            current=Decimal("0.2"),
            power=Decimal("46"),
            energy_kwh=Decimal("2.500000"),
            source=EnergyReading.Source.MANUAL,
        )

        with override_settings(
            WATTWISE_ELECTRICITY_TARIFF_PER_KWH=Decimal("562.1")
        ):
            response = self.client.get(reverse("energy:dashboard"))

        self.assertEqual(response.context["estimated_cost"], Decimal("1405.25"))
        self.assertContains(response, "UGX 562.1/kWh")
        self.assertContains(response, "effective October-December 2026")
        self.assertContains(response, "not a complete bill")
        self.assertContains(response, "does not model")
        self.assertContains(response, "time-of-use pricing")

    def test_dashboard_intelligence_uses_appliance_estimates_not_readings(self):
        Appliance.objects.create(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=2,
            average_daily_usage_hours=Decimal("8"),
        )
        EnergyReading.objects.create(
            device_id="sim-meter",
            voltage=Decimal("230"),
            current=Decimal("1"),
            power=Decimal("230"),
            energy_kwh=Decimal("100"),
            source=EnergyReading.Source.SIMULATED,
        )

        with override_settings(WATTWISE_ELECTRICITY_TARIFF_PER_KWH="250"):
            response = self.client.get(reverse("energy:dashboard"))

        self.assertEqual(
            response.context["energy_cost_analysis"][
                "estimated_daily_consumption_kwh"
            ],
            Decimal("0.800000"),
        )
        self.assertEqual(
            response.context["energy_cost_analysis"]["estimated_daily_cost"],
            Decimal("200.00"),
        )
        self.assertEqual(response.context["simulated_energy"], Decimal("100"))
        self.assertContains(response, "simulated 100.000 kWh")

    def test_appliance_registration_form_creates_appliance(self):
        response = self.client.post(
            reverse("energy:add_appliance"),
            {
                "name": "Desk fan",
                "category": Appliance.Category.OTHER,
                "rated_power_watts": "50",
                "quantity": "2",
                "average_daily_usage_hours": "8",
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("energy:dashboard"))
        self.assertTrue(Appliance.objects.filter(name="Desk fan").exists())

    def test_manual_reading_submission_saves_as_manual(self):
        appliance = Appliance.objects.create(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=1,
            average_daily_usage_hours=Decimal("8"),
        )

        response = self.client.post(
            reverse("energy:submit_reading"),
            {
                "device_id": "hostel-meter-1",
                "appliance": appliance.pk,
                "voltage": "230",
                "current": "0.2",
                "power": "46",
                "energy_kwh": "0.046",
                "source": "simulated",
            },
        )

        self.assertRedirects(response, reverse("energy:dashboard"))
        reading = EnergyReading.objects.get(device_id="hostel-meter-1")
        self.assertEqual(reading.source, EnergyReading.Source.MANUAL)
        self.assertEqual(reading.appliance, appliance)

    def test_invalid_manual_reading_is_not_saved_and_shows_errors(self):
        response = self.client.post(
            reverse("energy:submit_reading"),
            {
                "device_id": "hostel-meter-1",
                "appliance": "",
                "voltage": "230",
                "current": "0.2",
                "power": "46",
                "energy_kwh": "-0.1",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(EnergyReading.objects.count(), 0)
        self.assertTrue(response.context["reading_form"].errors)

    def test_manual_form_rejects_unknown_appliance(self):
        form = EnergyReadingForm(
            {
                "device_id": "hostel-meter-1",
                "appliance": "9999",
                "voltage": "230",
                "current": "0.2",
                "power": "46",
                "energy_kwh": "0.046",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("appliance", form.errors)

    def test_simulation_generates_plausible_values_and_is_explicitly_marked(self):
        appliance = Appliance.objects.create(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=2,
            average_daily_usage_hours=Decimal("8"),
        )

        reading = generate_simulated_reading(appliance)
        reading.refresh_from_db()

        self.assertEqual(reading.source, EnergyReading.Source.SIMULATED)
        self.assertEqual(reading.appliance, appliance)
        self.assertTrue(reading.device_id.startswith("sim-desk-fan-"))
        self.assertGreaterEqual(reading.voltage, Decimal("220"))
        self.assertLessEqual(reading.voltage, Decimal("240"))
        self.assertGreater(reading.current, Decimal("0"))
        self.assertGreater(reading.energy_kwh, Decimal("0"))
        self.assertGreaterEqual(
            reading.simulated_duration_hours,
            Decimal("0.2500"),
        )
        self.assertLessEqual(
            reading.simulated_duration_hours,
            Decimal("2.0000"),
        )
        expected_energy = (
            reading.power
            * reading.simulated_duration_hours
            / Decimal("1000")
        ).quantize(Decimal("0.000001"))
        self.assertEqual(reading.energy_kwh, expected_energy)
        self.assertGreaterEqual(reading.power, Decimal("75"))
        self.assertLessEqual(reading.power, Decimal("105"))

    def test_manual_readings_have_no_simulated_duration(self):
        response = self.client.post(
            reverse("energy:submit_reading"),
            {
                "device_id": "manual-meter",
                "appliance": "",
                "voltage": "230",
                "current": "0.2",
                "power": "46",
                "energy_kwh": "0.046",
            },
        )

        self.assertRedirects(response, reverse("energy:dashboard"))
        reading = EnergyReading.objects.get(device_id="manual-meter")
        self.assertIsNone(reading.simulated_duration_hours)

    def test_manual_reading_cannot_store_a_simulated_duration(self):
        reading = EnergyReading(
            device_id="manual-meter",
            voltage=Decimal("230"),
            current=Decimal("0.2"),
            power=Decimal("46"),
            energy_kwh=Decimal("0.046"),
            simulated_duration_hours=Decimal("1.0000"),
            source=EnergyReading.Source.MANUAL,
        )

        with self.assertRaises(ValidationError):
            reading.full_clean()

    def test_simulation_endpoint_generates_only_after_post(self):
        appliance = Appliance.objects.create(
            name="Desk fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=1,
            average_daily_usage_hours=Decimal("8"),
        )

        response = self.client.get(reverse("energy:dashboard"))
        self.assertEqual(EnergyReading.objects.count(), 0)
        self.assertContains(response, "not an actual sensor measurement")

        response = self.client.post(
            reverse("energy:simulate_reading"),
            {"appliance": appliance.pk},
        )

        self.assertRedirects(response, reverse("energy:dashboard"))
        reading = EnergyReading.objects.get()
        self.assertEqual(reading.source, EnergyReading.Source.SIMULATED)
        self.assertEqual(reading.appliance, appliance)
        self.assertIsNotNone(reading.simulated_duration_hours)

        dashboard_response = self.client.get(reverse("energy:dashboard"))
        self.assertContains(
            dashboard_response,
            "assumed; not measured operating time",
        )

    def test_dashboard_shows_latest_measurements_and_separates_history_sources(self):
        EnergyReading.objects.create(
            device_id="manual-meter",
            voltage=Decimal("230"),
            current=Decimal("0.200"),
            power=Decimal("46"),
            energy_kwh=Decimal("0.050000"),
            source=EnergyReading.Source.MANUAL,
        )
        EnergyReading.objects.create(
            device_id="sim-meter",
            voltage=Decimal("235"),
            current=Decimal("0.100"),
            power=Decimal("23"),
            energy_kwh=Decimal("0.025000"),
            source=EnergyReading.Source.SIMULATED,
        )

        response = self.client.get(reverse("energy:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Latest voltage")
        self.assertContains(response, "Manual")
        self.assertContains(response, "Simulated")
        self.assertEqual(len(response.context["history"]), 7)
        self.assertTrue(response.context["has_history"])
        self.assertAlmostEqual(
            sum(day["manual"] for day in response.context["history"]),
            0.05,
        )
        self.assertAlmostEqual(
            sum(day["simulated"] for day in response.context["history"]),
            0.025,
        )


@override_settings(
    GEMINI_API_KEY="test-api-key",
    GEMINI_MODEL="test-model",
    WATTWISE_ELECTRICITY_TARIFF_PER_KWH="250",
)
class AIAnalysisServiceTests(TestCase):
    def setUp(self):
        self.client_mock = MagicMock()
        self.client_mock.__enter__.return_value = self.client_mock
        self.client_mock.models.generate_content.return_value = SimpleNamespace(
            text="Review the largest estimated users and verify manual readings."
        )

    def create_reading(self, day, source, energy_kwh):
        recorded_at = timezone.make_aware(
            datetime.combine(day, time(hour=12)),
            timezone.get_current_timezone(),
        )
        return EnergyReading.objects.create(
            device_id=f"{source}-{day.isoformat()}",
            voltage=Decimal("230"),
            current=Decimal("0.2"),
            power=Decimal("46"),
            energy_kwh=Decimal(energy_kwh),
            source=source,
            recorded_at=recorded_at,
        )

    @patch("energy.ai_service.genai.Client")
    def test_analysis_uses_mocked_gemini_and_returns_readable_text(self, client_factory):
        appliance = Appliance.objects.create(
            name="Dining hall lighting",
            category=Appliance.Category.LIGHTING,
            rated_power_watts=Decimal("50"),
            quantity=10,
            average_daily_usage_hours=Decimal("8"),
        )
        self.create_reading(
            timezone.localdate(),
            EnergyReading.Source.MANUAL,
            "1.25",
        )
        client_factory.return_value = self.client_mock

        analysis = analyze_energy()

        self.assertIn("Review the largest estimated users", analysis)
        client_factory.assert_called_once()
        call = self.client_mock.models.generate_content.call_args
        self.assertEqual(call.kwargs["model"], "test-model")
        self.assertNotIn("test-api-key", call.kwargs["contents"])
        self.assertIn(appliance.name, call.kwargs["contents"])

    @override_settings(GEMINI_API_KEY="")
    @patch("energy.ai_service.genai.Client")
    def test_missing_api_key_is_reported_without_calling_gemini(
        self,
        client_factory,
    ):
        with self.assertRaises(AIConfigurationError):
            analyze_energy()

        client_factory.assert_not_called()

    @patch("energy.ai_service.genai.Client")
    def test_quota_and_provider_errors_are_returned_as_safe_errors(
        self,
        client_factory,
    ):
        client_factory.return_value = self.client_mock
        self.client_mock.models.generate_content.side_effect = APIError(
            429,
            {"error": {"status": "RESOURCE_EXHAUSTED", "message": "private detail"}},
        )
        with self.assertRaises(AIQuotaError) as quota_error:
            analyze_energy()
        self.assertNotIn("private detail", quota_error.exception.user_message)

        self.client_mock.models.generate_content.side_effect = APIError(
            503,
            {"error": {"status": "UNAVAILABLE", "message": "private detail"}},
        )
        with self.assertRaises(AIProviderError) as provider_error:
            analyze_energy()
        self.assertNotIn("private detail", provider_error.exception.user_message)

    @patch("energy.ai_service.genai.Client")
    def test_api_error_diagnostics_log_status_and_sanitized_detail(
        self,
        client_factory,
    ):
        client_factory.return_value = self.client_mock
        self.client_mock.models.generate_content.side_effect = APIError(
            401,
            {
                "error": {
                    "status": "UNAUTHENTICATED",
                    "message": "secret=test-api-key private user detail",
                }
            },
        )

        with self.assertLogs("energy.ai_service", level="ERROR") as captured:
            with self.assertRaises(AIProviderError):
                analyze_energy()

        diagnostic = "\n".join(captured.output)
        self.assertIn("exception_type=APIError", diagnostic)
        self.assertIn("http_status=401", diagnostic)
        self.assertIn("rejected the configured credentials", diagnostic)
        self.assertNotIn("test-api-key", diagnostic)
        self.assertNotIn("private user detail", diagnostic)

    @patch("energy.ai_service.genai.Client")
    def test_network_and_invalid_response_errors_are_handled(self, client_factory):
        client_factory.return_value = self.client_mock
        self.client_mock.models.generate_content.side_effect = httpx.ConnectError(
            "private network detail"
        )
        with self.assertLogs("energy.ai_service", level="ERROR") as captured:
            with self.assertRaises(AIProviderError):
                analyze_energy()
        diagnostic = "\n".join(captured.output)
        self.assertIn("exception_type=ConnectError", diagnostic)
        self.assertIn("http_status=unavailable", diagnostic)
        self.assertNotIn("private network detail", diagnostic)

        self.client_mock.models.generate_content.side_effect = None
        self.client_mock.models.generate_content.return_value = SimpleNamespace(
            text=" "
        )
        with self.assertRaises(AIResponseError):
            analyze_energy()

    @patch("energy.ai_service.genai.Client")
    def test_empty_energy_data_is_explicitly_insufficient(self, client_factory):
        client_factory.return_value = self.client_mock

        context = build_analysis_context()
        analysis = analyze_energy()

        self.assertEqual(
            context["appliance_estimates"]["active_appliance_count"],
            0,
        )
        self.assertEqual(
            context["recorded_readings"]["all_time"]["manual"]["reading_count"],
            0,
        )
        self.assertEqual(
            context["recorded_readings"]["manual_reading_trend_comparison"][
                "status"
            ],
            "insufficient",
        )
        self.assertTrue(analysis)

    def test_manual_and_simulated_readings_are_kept_separate(self):
        today = timezone.localdate()
        self.create_reading(today, EnergyReading.Source.MANUAL, "1.25")
        self.create_reading(today, EnergyReading.Source.SIMULATED, "9.50")

        context = build_analysis_context()
        reading_context = context["recorded_readings"]

        self.assertEqual(
            Decimal(reading_context["all_time"]["manual"]["energy_kwh"]),
            Decimal("1.250000"),
        )
        self.assertEqual(
            Decimal(reading_context["all_time"]["simulated"]["energy_kwh"]),
            Decimal("9.500000"),
        )
        today_history = reading_context["daily_history_last_14_days"][-1]
        self.assertEqual(
            Decimal(today_history["manual"]["energy_kwh"]),
            Decimal("1.250000"),
        )
        self.assertEqual(
            Decimal(today_history["simulated"]["energy_kwh"]),
            Decimal("9.500000"),
        )
        self.assertIn(
            "Demonstration data only",
            reading_context["all_time"]["simulated"]["description"],
        )

    def test_appliance_estimates_are_separate_from_recorded_readings(self):
        Appliance.objects.create(
            name="Laundry room fan",
            category=Appliance.Category.OTHER,
            rated_power_watts=Decimal("50"),
            quantity=2,
            average_daily_usage_hours=Decimal("8"),
        )
        self.create_reading(
            timezone.localdate(),
            EnergyReading.Source.MANUAL,
            "100",
        )

        context = build_analysis_context()

        self.assertEqual(
            context["appliance_estimates"]["estimated_total_daily_kwh"],
            "0.800000",
        )
        self.assertEqual(
            Decimal(
                context["recorded_readings"]["all_time"]["manual"]["energy_kwh"]
            ),
            Decimal("100.000000"),
        )
        self.assertIn(
            "not measured consumption",
            context["appliance_estimates"]["basis"],
        )

    def test_insufficient_manual_history_does_not_create_a_comparison(self):
        today = timezone.localdate()
        for offset in (10, 12, 13):
            self.create_reading(
                today - timedelta(days=offset),
                EnergyReading.Source.MANUAL,
                "1",
            )
        for offset in (0, 1, 2, 3, 4, 5, 6):
            self.create_reading(
                today - timedelta(days=offset),
                EnergyReading.Source.SIMULATED,
                "100",
            )

        comparison = build_analysis_context()["recorded_readings"][
            "manual_reading_trend_comparison"
        ]

        self.assertEqual(comparison["status"], "insufficient")
        self.assertEqual(comparison["previous_period_days_with_manual_readings"], 3)
        self.assertEqual(comparison["recent_period_days_with_manual_readings"], 0)


@override_settings(STORAGES=TEST_STORAGES)
class AIAnalysisViewTests(TestCase):
    @patch("energy.views.analyze_energy", return_value="Evidence-based advice.")
    def test_post_displays_analysis_and_generated_timestamp(self, analyze_mock):
        response = self.client.post(reverse("energy:analyze_energy"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Evidence-based advice.")
        self.assertContains(response, "Generated")
        self.assertContains(response, "AI recommendations are advisory")
        analyze_mock.assert_called_once_with()

    @patch(
        "energy.views.analyze_energy",
        return_value="## Summary\n\n**High use**\n\n<img src=x onerror=alert(1)>",
    )
    def test_analysis_markdown_is_embedded_as_safe_json_data(self, analyze_mock):
        response = self.client.post(reverse("energy:analyze_energy"))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="ai-analysis-markdown-data"')
        self.assertIn("## Summary", content)
        self.assertIn(r"\u003Cimg src=x onerror=alert(1)\u003E", content)
        self.assertNotIn("<img src=x onerror=alert(1)>", content)
        analyze_mock.assert_called_once_with()

    @patch(
        "energy.views.analyze_energy",
        side_effect=AIConfigurationError,
    )
    def test_post_displays_safe_error_without_provider_details(self, analyze_mock):
        response = self.client.post(reverse("energy:analyze_energy"))

        self.assertEqual(response.status_code, 503)
        self.assertContains(
            response,
            "AI analysis is not configured",
            status_code=503,
        )
        analyze_mock.assert_called_once_with()

    @patch("energy.views.analyze_energy", side_effect=AIProviderError)
    def test_post_preserves_provider_unavailable_message(self, analyze_mock):
        response = self.client.post(reverse("energy:analyze_energy"))

        self.assertEqual(response.status_code, 503)
        self.assertContains(
            response,
            "The AI analysis service could not be reached. Please try again later.",
            status_code=503,
        )
        analyze_mock.assert_called_once_with()

    @patch("energy.views.analyze_energy")
    def test_get_does_not_trigger_analysis(self, analyze_mock):
        response = self.client.get(reverse("energy:analyze_energy"))

        self.assertRedirects(response, reverse("energy:dashboard"))
        analyze_mock.assert_not_called()

    @patch("energy.views.analyze_energy")
    def test_analysis_endpoint_requires_csrf(self, analyze_mock):
        csrf_client = Client(enforce_csrf_checks=True)

        response = csrf_client.post(reverse("energy:analyze_energy"))

        self.assertEqual(response.status_code, 403)
        analyze_mock.assert_not_called()
