from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .notion_forms import NotionTaskForm
from .notion_service import (
    NotionAPIError,
    NotionIntegrationError,
    NotionService,
    NotionTaskNotFoundError,
)


def _load_workspace(service):
    workspace = service.load_workspace()
    assignee_users = []
    assignment_warning = ""
    assignee_property = workspace.task_properties.get("Assignee", {})

    if assignee_property.get("type") == "people":
        try:
            assignee_users.extend(service.list_users())
        except NotionAPIError as error:
            if error.status_code != 403:
                raise
            assignment_warning = (
                "Notion user-information access is required to choose assignees. "
                "Existing assignments are still shown."
            )

        known_users = {user["id"]: user for user in assignee_users}
        for task in workspace.tasks:
            for user in task["assignee_users"]:
                known_users.setdefault(user["id"], user)
        assignee_users = sorted(
            known_users.values(), key=lambda user: user["name"].casefold()
        )

    return workspace, assignee_users, assignment_warning


def _task_form(workspace, assignee_users, *, task=None, data=None):
    return NotionTaskForm(
        data,
        task_properties=workspace.task_properties,
        status_options=NotionService.status_options(workspace.task_properties),
        assignee_users=assignee_users,
        task=task,
    )


def _workspace_context(
    workspace,
    assignee_users,
    assignment_warning,
    *,
    create_form=None,
    update_forms=None,
):
    update_forms = update_forms or {}
    tasks = []
    for task in workspace.tasks:
        task_context = dict(task)
        task_context["form"] = update_forms.get(task["id"]) or _task_form(
            workspace, assignee_users, task=task
        )
        tasks.append(task_context)

    return {
        "project": workspace.project,
        "tasks": tasks,
        "create_form": create_form or _task_form(workspace, assignee_users),
        "assignment_warning": assignment_warning,
    }


def _integration_error(request, error, *, status=503):
    return render(
        request,
        "energy/notion_tasks.html",
        {"integration_error": error.user_message},
        status=status,
    )


@staff_member_required
def notion_tasks(request):
    try:
        workspace, assignee_users, assignment_warning = _load_workspace(
            NotionService()
        )
    except NotionIntegrationError as error:
        return _integration_error(request, error)

    return render(
        request,
        "energy/notion_tasks.html",
        _workspace_context(workspace, assignee_users, assignment_warning),
    )


@staff_member_required
@require_POST
def create_notion_task(request):
    try:
        service = NotionService()
        workspace, assignee_users, assignment_warning = _load_workspace(service)
    except NotionIntegrationError as error:
        return _integration_error(request, error)

    form = _task_form(
        workspace, assignee_users, data=request.POST
    )
    if not form.is_valid():
        return render(
            request,
            "energy/notion_tasks.html",
            _workspace_context(
                workspace,
                assignee_users,
                assignment_warning,
                create_form=form,
            ),
            status=400,
        )

    optional_fields = [
        field_name
        for field_name in ("status", "due_date", "assignee")
        if field_name in form.fields
        and form.cleaned_data.get(field_name) not in ("", None, [])
    ]
    try:
        service.create_task(workspace, form.cleaned_data, optional_fields)
    except NotionIntegrationError as error:
        messages.error(request, error.user_message)
    else:
        messages.success(request, "Task added to the wattwise Notion project.")
    return redirect("energy:notion_tasks")


@staff_member_required
@require_POST
def update_notion_task(request, task_id):
    try:
        service = NotionService()
        workspace, assignee_users, assignment_warning = _load_workspace(service)
    except NotionIntegrationError as error:
        return _integration_error(request, error)

    task = next(
        (task for task in workspace.tasks if task["id"] == task_id),
        None,
    )
    if task is None:
        return _integration_error(
            request, NotionTaskNotFoundError(), status=404
        )

    form = _task_form(
        workspace,
        assignee_users,
        task=task,
        data=request.POST,
    )
    if not form.is_valid():
        return render(
            request,
            "energy/notion_tasks.html",
            _workspace_context(
                workspace,
                assignee_users,
                assignment_warning,
                update_forms={task_id: form},
            ),
            status=400,
        )

    changed_fields = form.changed_data
    try:
        service.update_task(
            workspace,
            task_id,
            form.cleaned_data,
            changed_fields,
        )
    except NotionIntegrationError as error:
        messages.error(request, error.user_message)
    else:
        if changed_fields:
            messages.success(request, "Task updated in Notion.")
        else:
            messages.info(request, "No task changes were submitted.")
    return redirect("energy:notion_tasks")
