from django.urls import path

from . import notion_views, views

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
    path("notion/tasks/", notion_views.notion_tasks, name="notion_tasks"),
    path(
        "notion/tasks/create/",
        notion_views.create_notion_task,
        name="create_notion_task",
    ),
    path(
        "notion/tasks/<str:task_id>/update/",
        notion_views.update_notion_task,
        name="update_notion_task",
    ),
]
