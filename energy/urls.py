from django.urls import path

from . import views

app_name = "energy"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("ai/analyse/", views.analyze_energy_view, name="analyze_energy"),
    path("appliances/add/", views.add_appliance, name="add_appliance"),
    path("readings/add/", views.submit_energy_reading, name="submit_reading"),
    path(
        "readings/simulate/",
        views.generate_simulated_reading_view,
        name="simulate_reading",
    ),
]
