from dataclasses import dataclass
import logging

import httpx
from django.conf import settings


logger = logging.getLogger(__name__)

NOTION_API_URL = "https://api.notion.com/v1"
NOTION_API_VERSION = "2026-12-01"
NOTION_TIMEOUT_SECONDS = 10.0
PROJECT_NAME = "wattwise"


class NotionIntegrationError(Exception):
    user_message = "The Notion integration could not complete the request."


class NotionConfigurationError(NotionIntegrationError):
    user_message = (
        "Notion is not configured correctly. Check the integration key and "
        "Projects and Tasks database IDs."
    )


class NotionProjectNotFoundError(NotionIntegrationError):
    user_message = (
        "The existing Notion project 'wattwise' could not be found. "
        "Check that it is named correctly and shared with the integration."
    )


class NotionTaskNotFoundError(NotionIntegrationError):
    user_message = "That task is no longer available in the wattwise project."


class NotionRateLimitError(NotionIntegrationError):
    def __init__(self, retry_after=None):
        self.retry_after = retry_after
        self.user_message = "Notion is receiving too many requests. Please retry shortly."
        if retry_after is not None:
            self.user_message = (
                f"Notion is receiving too many requests. Please retry in "
                f"{retry_after} seconds."
            )


class NotionAPIError(NotionIntegrationError):
    def __init__(self, status_code):
        self.status_code = status_code
        if status_code == 401:
            self.user_message = (
                "Notion authentication failed. Check the configured integration key."
            )
        elif status_code == 403:
            self.user_message = (
                "The Notion integration lacks access to a required database or capability."
            )
        elif status_code == 404:
            self.user_message = (
                "A configured Notion database or page could not be found or accessed."
            )
        else:
            self.user_message = (
                "Notion could not complete the request. Check the integration's "
                "database access and try again."
            )


class NotionUnavailableError(NotionIntegrationError):
    user_message = "Notion is temporarily unavailable. Please try again later."


@dataclass(frozen=True)
class NotionWorkspace:
    project: dict
    tasks: list[dict]
    project_id: str
    tasks_data_source_id: str
    task_properties: dict


class NotionService:
    def __init__(self, http_client=None):
        self.api_key = getattr(settings, "NOTION_API_KEY", "").strip()
        self.projects_database_id = getattr(
            settings, "NOTION_PROJECTS_DATABASE_ID", ""
        ).strip()
        self.tasks_database_id = getattr(
            settings, "NOTION_TASKS_DATABASE_ID", ""
        ).strip()
        self.http_client = http_client

        if not (
            self.api_key
            and self.projects_database_id
            and self.tasks_database_id
        ):
            raise NotionConfigurationError

    def _request(self, method, path, *, json=None, params=None):
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Notion-Version": NOTION_API_VERSION,
            "Content-Type": "application/json",
        }

        try:
            if self.http_client is not None:
                response = self.http_client.request(
                    method,
                    f"{NOTION_API_URL}{path}",
                    headers=headers,
                    json=json,
                    params=params,
                )
            else:
                with httpx.Client(timeout=NOTION_TIMEOUT_SECONDS) as client:
                    response = client.request(
                        method,
                        f"{NOTION_API_URL}{path}",
                        headers=headers,
                        json=json,
                        params=params,
                    )
        except httpx.TimeoutException:
            raise NotionUnavailableError from None
        except httpx.RequestError:
            raise NotionUnavailableError from None

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After", "")
            retry_after = int(retry_after) if retry_after.isdigit() else None
            logger.warning("Notion API rate limit reached.")
            raise NotionRateLimitError(retry_after)
        if response.status_code >= 500:
            logger.warning("Notion API returned HTTP %s.", response.status_code)
            raise NotionUnavailableError
        if not 200 <= response.status_code < 300:
            logger.warning("Notion API returned HTTP %s.", response.status_code)
            raise NotionAPIError(response.status_code)

        try:
            payload = response.json()
        except ValueError:
            raise NotionAPIError(response.status_code) from None
        if not isinstance(payload, dict):
            raise NotionAPIError(response.status_code)
        return payload

    def _data_source_id(self, database_id, expected_name):
        database = self._request("GET", f"/databases/{database_id}")
        sources = database.get("data_sources")
        if not isinstance(sources, list) or not sources:
            raise NotionConfigurationError

        valid_sources = [
            source
            for source in sources
            if isinstance(source, dict) and source.get("id")
        ]
        if len(valid_sources) == 1:
            return valid_sources[0]["id"]

        named_sources = [
            source
            for source in valid_sources
            if str(source.get("name", "")).casefold() == expected_name.casefold()
        ]
        if len(named_sources) == 1:
            return named_sources[0]["id"]
        raise NotionConfigurationError

    def _data_source(self, data_source_id):
        data_source = self._request(
            "GET", f"/data_sources/{data_source_id}"
        )
        properties = data_source.get("properties")
        if not isinstance(properties, dict):
            raise NotionConfigurationError
        return properties

    @staticmethod
    def _required_property(properties, name, expected_type):
        property_schema = properties.get(name)
        if (
            not isinstance(property_schema, dict)
            or property_schema.get("type") != expected_type
        ):
            raise NotionConfigurationError
        return property_schema

    def _query_data_source(
        self, data_source_id, properties, *, filter=None, property_names=()
    ):
        params = [
            ("filter_properties", name)
            for name in property_names
            if isinstance(properties.get(name), dict)
            and properties[name].get("id")
        ]
        body = {"page_size": 100}
        if filter is not None:
            body["filter"] = filter

        results = []
        while True:
            response = self._request(
                "POST",
                f"/data_sources/{data_source_id}/query",
                json=body,
                params=params,
            )
            page_results = response.get("results")
            if not isinstance(page_results, list) or any(
                not isinstance(page, dict) or not page.get("id")
                for page in page_results
            ):
                raise NotionAPIError(200)
            results.extend(page_results)

            if not response.get("has_more"):
                return results
            cursor = response.get("next_cursor")
            if not cursor:
                raise NotionAPIError(200)
            body["start_cursor"] = cursor

    @staticmethod
    def _property_value(page, name, property_schema):
        page_properties = page.get("properties", {})
        if not isinstance(page_properties, dict):
            return None
        value = page_properties.get(name)
        if not isinstance(value, dict):
            return None
        property_type = property_schema.get("type")
        return value.get(property_type)

    @classmethod
    def _text_value(cls, page, name, property_schema):
        value = cls._property_value(page, name, property_schema)
        property_type = property_schema.get("type")
        if property_type in {"title", "rich_text"} and isinstance(value, list):
            return "".join(
                item.get("plain_text", "")
                for item in value
                if isinstance(item, dict)
            )
        if property_type in {"select", "status"} and isinstance(value, dict):
            return value.get("name", "")
        if property_type == "date" and isinstance(value, dict):
            return value.get("start", "")
        if property_type == "people" and isinstance(value, list):
            return ", ".join(
                person.get("name") or person.get("id", "")
                for person in value
                if isinstance(person, dict)
            )
        if property_type == "multi_select" and isinstance(value, list):
            return ", ".join(
                option.get("name", "")
                for option in value
                if isinstance(option, dict) and option.get("name")
            )
        if property_type == "number" and value is not None:
            return str(value)
        if property_type == "checkbox" and isinstance(value, bool):
            return "Yes" if value else "No"
        if property_type in {"url", "email", "phone_number"} and isinstance(
            value, str
        ):
            return value
        return ""

    @classmethod
    def _people_values(cls, page, name, property_schema):
        value = cls._property_value(page, name, property_schema)
        if property_schema.get("type") != "people" or not isinstance(value, list):
            return []
        return [
            {
                "id": person["id"],
                "name": person.get("name") or person["id"][:8],
            }
            for person in value
            if isinstance(person, dict) and person.get("id")
        ]

    @staticmethod
    def _title(page, property_name, property_schema):
        return NotionService._text_value(page, property_name, property_schema)

    def load_workspace(self):
        projects_source_id = self._data_source_id(
            self.projects_database_id, "Projects"
        )
        tasks_source_id = self._data_source_id(self.tasks_database_id, "Tasks")
        project_properties = self._data_source(projects_source_id)
        task_properties = self._data_source(tasks_source_id)

        project_name = self._required_property(
            project_properties, "Name", "title"
        )
        task_name = self._required_property(task_properties, "Name", "title")
        self._required_property(task_properties, "Project", "relation")

        project_candidates = self._query_data_source(
            projects_source_id,
            project_properties,
            filter={
                "property": "Name",
                "title": {"contains": PROJECT_NAME},
            },
            property_names=("Name", "Lead", "Timeline"),
        )
        matches = [
            page
            for page in project_candidates
            if self._title(page, "Name", project_name).casefold()
            == PROJECT_NAME.casefold()
        ]
        if not matches:
            raise NotionProjectNotFoundError
        if len(matches) != 1:
            raise NotionConfigurationError

        project_page = matches[0]
        task_property_names = (
            "Name",
            "Assignee",
            "Status",
            "Due date",
            "Project",
        )
        task_pages = self._query_data_source(
            tasks_source_id,
            task_properties,
            filter={
                "property": "Project",
                "relation": {"contains": project_page["id"]},
            },
            property_names=task_property_names,
        )

        project = {
            "name": self._title(project_page, "Name", project_name),
            "lead": self._optional_text(
                project_page, project_properties, "Lead"
            ),
            "timeline": self._optional_text(
                project_page, project_properties, "Timeline"
            ),
            "url": project_page.get("url", ""),
        }
        tasks = []
        for page in task_pages:
            task = {
                "id": page.get("id", ""),
                "name": self._title(page, "Name", task_name),
                "url": page.get("url", ""),
                "status": self._optional_text(page, task_properties, "Status"),
                "due_date": self._optional_text(
                    page, task_properties, "Due date"
                ),
                "assignee": self._optional_text(
                    page, task_properties, "Assignee"
                ),
                "assignee_users": self._optional_people(
                    page, task_properties, "Assignee"
                ),
            }
            tasks.append(task)

        return NotionWorkspace(
            project=project,
            tasks=tasks,
            project_id=project_page["id"],
            tasks_data_source_id=tasks_source_id,
            task_properties=task_properties,
        )

    @classmethod
    def _optional_text(cls, page, properties, name):
        property_schema = properties.get(name)
        if not isinstance(property_schema, dict):
            return ""
        return cls._text_value(page, name, property_schema)

    @classmethod
    def _optional_people(cls, page, properties, name):
        property_schema = properties.get(name)
        if not isinstance(property_schema, dict):
            return []
        return cls._people_values(page, name, property_schema)

    def list_users(self):
        users = []
        params = [("page_size", 100)]
        while True:
            response = self._request("GET", "/users", params=params)
            page_users = response.get("results")
            if not isinstance(page_users, list):
                raise NotionAPIError(200)
            users.extend(
                {
                    "id": user["id"],
                    "name": user.get("name") or user["id"][:8],
                }
                for user in page_users
                if isinstance(user, dict) and user.get("id")
            )
            if not response.get("has_more"):
                return users
            cursor = response.get("next_cursor")
            if not cursor:
                raise NotionAPIError(200)
            params = [("page_size", 100), ("start_cursor", cursor)]

    @staticmethod
    def status_options(properties):
        property_schema = properties.get("Status")
        if not isinstance(property_schema, dict):
            return []
        property_type = property_schema.get("type")
        if property_type not in {"status", "select"}:
            return []
        options = property_schema.get(property_type, {}).get("options", [])
        return [
            option["name"]
            for option in options
            if isinstance(option, dict) and option.get("name")
        ]

    @staticmethod
    def select_assignee_options(properties):
        property_schema = properties.get("Assignee")
        if not isinstance(property_schema, dict) or property_schema.get("type") != "select":
            return []
        options = property_schema.get("select", {}).get("options", [])
        return [
            option["name"]
            for option in options
            if isinstance(option, dict) and option.get("name")
        ]

    @staticmethod
    def _write_property(properties, name, property_type, value):
        properties[name] = {property_type: value}

    def _task_properties(self, schema, values, field_names):
        properties = {}
        self._required_property(schema, "Name", "title")
        for field_name in field_names:
            if field_name == "name":
                self._write_property(
                    properties,
                    "Name",
                    "title",
                    [{"text": {"content": values["name"]}}],
                )
            elif field_name == "status":
                status_schema = schema.get("Status")
                if (
                    not isinstance(status_schema, dict)
                    or status_schema.get("type") not in {"status", "select"}
                ):
                    raise NotionConfigurationError
                property_type = status_schema["type"]
                if values.get("status"):
                    allowed_options = self.status_options(schema)
                    if values["status"] not in allowed_options:
                        raise NotionConfigurationError
                    self._write_property(
                        properties,
                        "Status",
                        property_type,
                        {"name": values["status"]},
                    )
                else:
                    self._write_property(properties, "Status", property_type, None)
            elif field_name == "due_date":
                date_schema = schema.get("Due date")
                if not isinstance(date_schema, dict) or date_schema.get("type") != "date":
                    raise NotionConfigurationError
                date_value = values.get("due_date")
                self._write_property(
                    properties,
                    "Due date",
                    "date",
                    {"start": date_value.isoformat()} if date_value else None,
                )
            elif field_name == "assignee":
                assignee_schema = schema.get("Assignee")
                if not isinstance(assignee_schema, dict):
                    raise NotionConfigurationError
                property_type = assignee_schema.get("type")
                if property_type == "people":
                    selected_users = values.get("assignee") or []
                    self._write_property(
                        properties,
                        "Assignee",
                        "people",
                        [{"id": user_id} for user_id in selected_users],
                    )
                elif property_type == "select":
                    selected_assignee = values.get("assignee", "")
                    options = self.select_assignee_options(schema)
                    if selected_assignee and selected_assignee not in options:
                        raise NotionConfigurationError
                    self._write_property(
                        properties,
                        "Assignee",
                        "select",
                        {"name": selected_assignee} if selected_assignee else None,
                    )
                else:
                    raise NotionConfigurationError
        return properties

    def create_task(self, workspace, values, field_names):
        properties = self._task_properties(
            workspace.task_properties,
            values,
            ("name", *field_names),
        )
        self._required_property(
            workspace.task_properties, "Project", "relation"
        )
        properties["Project"] = {"relation": [{"id": workspace.project_id}]}
        return self._request(
            "POST",
            "/pages",
            json={
                "parent": {"data_source_id": workspace.tasks_data_source_id},
                "properties": properties,
            },
        )

    def update_task(self, workspace, task_id, values, changed_fields):
        if not any(task["id"] == task_id for task in workspace.tasks):
            raise NotionTaskNotFoundError
        if not changed_fields:
            return None
        properties = self._task_properties(
            workspace.task_properties, values, changed_fields
        )
        return self._request(
            "PATCH",
            f"/pages/{task_id}",
            json={"properties": properties},
        )
