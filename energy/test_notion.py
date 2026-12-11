from datetime import date
import json
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .notion_service import (
    NOTION_API_VERSION,
    NotionAPIError,
    NotionConfigurationError,
    NotionIntegrationError,
    NotionRateLimitError,
    NotionService,
    NotionUnavailableError,
    NotionWorkspace,
)


NOTION_SETTINGS = {
    "NOTION_API_KEY": "test-notion-key",
    "NOTION_PROJECTS_DATABASE_ID": "projects-database",
    "NOTION_TASKS_DATABASE_ID": "tasks-database",
}

PROJECT_PROPERTIES = {
    "Name": {"id": "title", "type": "title", "title": {}},
    "Lead": {"id": "lead", "type": "rich_text", "rich_text": {}},
    "Timeline": {"id": "timeline", "type": "date", "date": {}},
}

TASK_PROPERTIES = {
    "Name": {"id": "title", "type": "title", "title": {}},
    "Assignee": {"id": "assignee", "type": "people", "people": {}},
    "Status": {
        "id": "status",
        "type": "status",
        "status": {
            "options": [
                {"name": "To do"},
                {"name": "In progress"},
                {"name": "Done"},
            ]
        },
    },
    "Due date": {"id": "due", "type": "date", "date": {}},
    "Project": {
        "id": "project",
        "type": "relation",
        "relation": {"data_source_id": "projects-source"},
    },
}

PROJECT_PAGE = {
    "id": "wattwise-page",
    "url": "https://www.notion.so/wattwise-page",
    "properties": {
        "Name": {"title": [{"plain_text": "wattwise"}]},
        "Lead": {"rich_text": [{"plain_text": "Existing lead"}]},
        "Timeline": {"date": {"start": "2026-05-01", "end": None}},
    },
}

TASK_PAGE = {
    "id": "existing-task",
    "url": "https://www.notion.so/existing-task",
    "properties": {
        "Name": {"title": [{"plain_text": "Review energy readings"}]},
        "Assignee": {
            "people": [{"id": "person-1", "name": "Existing user"}]
        },
        "Status": {"status": {"name": "In progress"}},
        "Due date": {"date": {"start": "2026-05-15", "end": None}},
        "Project": {"relation": [{"id": "wattwise-page"}]},
    },
}


def json_response(body, status_code=200, headers=None):
    return httpx.Response(
        status_code,
        json=body,
        headers=headers,
    )


@override_settings(**NOTION_SETTINGS)
class NotionServiceTests(SimpleTestCase):
    def make_service(self, handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        return NotionService(http_client=client)

    def workspace(self, tasks=None):
        return NotionWorkspace(
            project={"name": "wattwise", "lead": "", "timeline": "", "url": ""},
            tasks=tasks or [{"id": "existing-task"}],
            project_id="wattwise-page",
            tasks_data_source_id="tasks-source",
            task_properties=TASK_PROPERTIES,
        )

    def test_loads_existing_project_and_only_its_related_tasks(self):
        requests = []

        def handler(request):
            requests.append(request)
            path = request.url.path
            if path == "/v1/databases/projects-database":
                return json_response(
                    {"data_sources": [{"id": "projects-source", "name": "Projects"}]}
                )
            if path == "/v1/databases/tasks-database":
                return json_response(
                    {"data_sources": [{"id": "tasks-source", "name": "Tasks"}]}
                )
            if path == "/v1/data_sources/projects-source":
                return json_response({"properties": PROJECT_PROPERTIES})
            if path == "/v1/data_sources/tasks-source":
                return json_response({"properties": TASK_PROPERTIES})
            if path == "/v1/data_sources/projects-source/query":
                return json_response({"results": [PROJECT_PAGE], "has_more": False})
            if path == "/v1/data_sources/tasks-source/query":
                return json_response({"results": [TASK_PAGE], "has_more": False})
            self.fail(f"Unexpected Notion request path: {path}")

        workspace = self.make_service(handler).load_workspace()

        self.assertEqual(workspace.project["name"], "wattwise")
        self.assertEqual(workspace.project["lead"], "Existing lead")
        self.assertEqual(workspace.tasks[0]["name"], "Review energy readings")
        self.assertEqual(workspace.tasks[0]["status"], "In progress")
        self.assertEqual(workspace.tasks[0]["assignee_users"][0]["id"], "person-1")

        project_query = requests[4]
        task_query = requests[5]
        self.assertEqual(
            project_query.headers["Notion-Version"],
            NOTION_API_VERSION,
        )
        self.assertEqual(
            json.loads(task_query.content)["filter"],
            {
                "property": "Project",
                "relation": {"contains": "wattwise-page"},
            },
        )
        self.assertFalse(any(request.url.path == "/v1/pages" for request in requests))

    def test_creates_task_with_actual_schema_values_and_project_relation(self):
        requests = []

        def handler(request):
            requests.append(request)
            return json_response({"id": "new-task"})

        service = self.make_service(handler)
        result = service.create_task(
            self.workspace(),
            {
                "name": "Plan meter checks",
                "status": "To do",
                "due_date": date(2026, 6, 10),
                "assignee": ["person-1"],
            },
            ("status", "due_date", "assignee"),
        )

        body = json.loads(requests[0].content)
        self.assertEqual(result["id"], "new-task")
        self.assertEqual(body["parent"], {"data_source_id": "tasks-source"})
        self.assertEqual(
            body["properties"],
            {
                "Name": {"title": [{"text": {"content": "Plan meter checks"}}]},
                "Status": {"status": {"name": "To do"}},
                "Due date": {"date": {"start": "2026-06-10"}},
                "Assignee": {"people": [{"id": "person-1"}]},
                "Project": {"relation": [{"id": "wattwise-page"}]},
            },
        )

    def test_updates_only_changed_properties_and_does_not_change_project(self):
        requests = []

        def handler(request):
            requests.append(request)
            return json_response({"id": "existing-task"})

        self.make_service(handler).update_task(
            self.workspace(),
            "existing-task",
            {"status": "Done"},
            ["status"],
        )

        self.assertEqual(requests[0].method, "PATCH")
        self.assertEqual(requests[0].url.path, "/v1/pages/existing-task")
        self.assertEqual(
            json.loads(requests[0].content),
            {"properties": {"Status": {"status": {"name": "Done"}}}},
        )

    def test_rejects_task_updates_outside_the_loaded_project(self):
        service = self.make_service(
            lambda request: self.fail("No request should be sent")
        )

        with self.assertRaises(NotionIntegrationError):
            service.update_task(
                self.workspace(),
                "unrelated-task",
                {"status": "Done"},
                ["status"],
            )

    def test_rejects_status_values_not_in_the_notion_schema(self):
        service = self.make_service(
            lambda request: self.fail("No request should be sent")
        )

        with self.assertRaises(NotionConfigurationError):
            service.create_task(
                self.workspace(),
                {"name": "Plan meter checks", "status": "Invented status"},
                ("status",),
            )

    def test_loads_user_options_from_all_notion_user_pages(self):
        requests = []

        def handler(request):
            requests.append(request)
            if "start_cursor" not in request.url.params:
                return json_response(
                    {
                        "results": [{"id": "person-1", "name": "Ada"}],
                        "has_more": True,
                        "next_cursor": "next-page",
                    }
                )
            return json_response(
                {
                    "results": [{"id": "person-2", "name": "Grace"}],
                    "has_more": False,
                }
            )

        users = self.make_service(handler).list_users()

        self.assertEqual(
            users,
            [
                {"id": "person-1", "name": "Ada"},
                {"id": "person-2", "name": "Grace"},
            ],
        )
        self.assertEqual(requests[1].url.params["start_cursor"], "next-page")

    def test_missing_configuration_fails_without_exposing_credentials(self):
        with override_settings(
            NOTION_API_KEY="",
            NOTION_PROJECTS_DATABASE_ID="",
            NOTION_TASKS_DATABASE_ID="",
        ):
            with self.assertRaises(NotionConfigurationError):
                NotionService()

    def test_rate_limit_and_timeout_errors_are_sanitized(self):
        rate_limited_service = self.make_service(
            lambda request: json_response(
                {"message": "secret token content"},
                status_code=429,
                headers={"Retry-After": "4"},
            )
        )
        with self.assertRaises(NotionRateLimitError) as rate_error:
            rate_limited_service._request("GET", "/users")
        self.assertEqual(rate_error.exception.retry_after, 4)
        self.assertNotIn("secret token", rate_error.exception.user_message)

        def timeout_handler(request):
            raise httpx.ConnectTimeout("private connection detail")

        timeout_service = self.make_service(timeout_handler)
        with self.assertRaises(NotionUnavailableError) as timeout_error:
            timeout_service._request("GET", "/users")
        self.assertNotIn(
            "private connection detail",
            timeout_error.exception.user_message,
        )

    def test_forbidden_api_error_does_not_include_notion_response_body(self):
        service = self.make_service(
            lambda request: json_response(
                {"message": "private Notion response"},
                status_code=403,
            )
        )

        with self.assertRaises(NotionAPIError) as error:
            service._request("GET", "/users")

        self.assertEqual(error.exception.status_code, 403)
        self.assertNotIn("private Notion response", error.exception.user_message)


class NotionViewAccessTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            username="staff",
            password="test-password",
            is_staff=True,
        )

    def mock_service(self, service_class, *, tasks=None):
        service_class.status_options.side_effect = NotionService.status_options
        service = service_class.return_value
        service.load_workspace.return_value = NotionWorkspace(
            project={
                "name": "wattwise",
                "lead": "",
                "timeline": "",
                "url": "",
            },
            tasks=tasks or [],
            project_id="wattwise-page",
            tasks_data_source_id="tasks-source",
            task_properties=TASK_PROPERTIES,
        )
        service.list_users.return_value = [
            {"id": "person-1", "name": "Existing user"}
        ]
        return service

    def test_anonymous_users_are_redirected_to_existing_admin_login(self):
        response = self.client.get(reverse("energy:notion_tasks"))

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/admin/login/"))

    def test_dashboard_navigation_shows_notion_link_only_to_staff(self):
        notion_link = f'href="{reverse("energy:notion_tasks")}"'

        response = self.client.get(reverse("energy:dashboard"))
        self.assertNotContains(response, notion_link)

        self.client.force_login(self.staff)
        response = self.client.get(reverse("energy:dashboard"))
        self.assertContains(response, notion_link)

    @patch("energy.notion_views.NotionService")
    def test_staff_can_view_tasks_without_exposing_them_on_public_dashboard(
        self, service_class
    ):
        self.mock_service(service_class)
        self.client.force_login(self.staff)

        response = self.client.get(reverse("energy:notion_tasks"))
        self.client.logout()
        dashboard_response = self.client.get(reverse("energy:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "wattwise")
        self.assertContains(response, "Add a task")
        self.assertNotContains(dashboard_response, "Notion tasks")

    @patch("energy.notion_views.NotionService")
    def test_staff_can_create_task_using_schema_options(self, service_class):
        service = self.mock_service(service_class)
        self.client.force_login(self.staff)

        response = self.client.post(
            reverse("energy:create_notion_task"),
            {
                "name": "Plan meter checks",
                "status": "To do",
                "due_date": "2026-06-10",
                "assignee": ["person-1"],
            },
        )

        self.assertRedirects(response, reverse("energy:notion_tasks"))
        service.create_task.assert_called_once()
        values = service.create_task.call_args.args[1]
        self.assertEqual(values["name"], "Plan meter checks")
        self.assertEqual(values["status"], "To do")
        self.assertEqual(values["due_date"], date(2026, 6, 10))
        self.assertEqual(values["assignee"], ["person-1"])
        self.assertEqual(
            service.create_task.call_args.args[2],
            ["status", "due_date", "assignee"],
        )

    @patch("energy.notion_views.NotionService")
    def test_staff_updates_only_fields_changed_in_the_task_form(
        self, service_class
    ):
        task = {
            "id": "existing-task",
            "name": "Review energy readings",
            "status": "In progress",
            "due_date": "2026-05-15",
            "assignee": "Existing user",
            "assignee_users": [{"id": "person-1", "name": "Existing user"}],
            "url": "",
        }
        service = self.mock_service(service_class, tasks=[task])
        self.client.force_login(self.staff)

        response = self.client.post(
            reverse(
                "energy:update_notion_task",
                kwargs={"task_id": "existing-task"},
            ),
            {
                "name": "Review energy readings",
                "status": "Done",
                "due_date": "2026-05-15",
                "assignee": ["person-1"],
            },
        )

        self.assertRedirects(response, reverse("energy:notion_tasks"))
        service.update_task.assert_called_once()
        self.assertEqual(
            service.update_task.call_args.args[3],
            ["status"],
        )

    @patch("energy.notion_views.NotionService")
    def test_removed_status_option_is_not_reset_during_an_unrelated_edit(
        self, service_class
    ):
        task = {
            "id": "existing-task",
            "name": "Review energy readings",
            "status": "Legacy status",
            "due_date": "2026-05-15",
            "assignee": "Existing user",
            "assignee_users": [{"id": "person-1", "name": "Existing user"}],
            "url": "",
        }
        service = self.mock_service(service_class, tasks=[task])
        self.client.force_login(self.staff)

        response = self.client.post(
            reverse(
                "energy:update_notion_task",
                kwargs={"task_id": "existing-task"},
            ),
            {
                "name": "Review updated energy readings",
                "status": "",
                "due_date": "2026-05-15",
                "assignee": ["person-1"],
            },
        )

        self.assertRedirects(response, reverse("energy:notion_tasks"))
        self.assertEqual(
            service.update_task.call_args.args[3],
            ["name"],
        )

    def test_notion_mutations_require_csrf_tokens(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.staff)

        response = csrf_client.post(
            reverse("energy:create_notion_task"),
            {"name": "Plan meter checks"},
        )

        self.assertEqual(response.status_code, 403)
