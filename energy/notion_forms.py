from datetime import date

from django import forms


class NotionTaskForm(forms.Form):
    name = forms.CharField(
        label="Task",
        max_length=200,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    def __init__(
        self,
        *args,
        task_properties,
        status_options=(),
        assignee_users=(),
        task=None,
        **kwargs,
    ):
        initial = dict(kwargs.pop("initial", {}))
        status_options = tuple(status_options)
        assignee_property = task_properties.get("Assignee", {})
        assignee_select_options = [
            option["name"]
            for option in assignee_property.get("select", {}).get("options", [])
            if isinstance(option, dict) and option.get("name")
        ]
        if task:
            initial.setdefault("name", task["name"])
            if task["status"] in status_options:
                initial.setdefault("status", task["status"])
            due_date = task["due_date"][:10]
            initial.setdefault(
                "due_date",
                date.fromisoformat(due_date) if due_date else None,
            )
            if task_properties.get("Assignee", {}).get("type") == "people":
                initial.setdefault(
                    "assignee",
                    [person["id"] for person in task["assignee_users"]],
                )
            elif task["assignee"] in assignee_select_options:
                initial.setdefault("assignee", task["assignee"])
        kwargs["initial"] = initial
        super().__init__(*args, **kwargs)

        status_property = task_properties.get("Status", {})
        if (
            status_property.get("type") in {"status", "select"}
            and status_options
        ):
            self.fields["status"] = forms.ChoiceField(
                label="Status",
                required=False,
                choices=[("", "Use Notion default")] + [
                    (option, option) for option in status_options
                ],
                widget=forms.Select(attrs={"class": "form-select"}),
            )

        due_date_property = task_properties.get("Due date", {})
        if due_date_property.get("type") == "date":
            self.fields["due_date"] = forms.DateField(
                label="Due date",
                required=False,
                widget=forms.DateInput(
                    attrs={"class": "form-control", "type": "date"},
                    format="%Y-%m-%d",
                ),
            )

        if assignee_property.get("type") == "people" and assignee_users:
            self.fields["assignee"] = forms.MultipleChoiceField(
                label="Assignee",
                required=False,
                choices=[
                    (user["id"], user["name"]) for user in assignee_users
                ],
                widget=forms.SelectMultiple(attrs={"class": "form-select"}),
            )
        elif assignee_property.get("type") == "select":
            if assignee_select_options:
                self.fields["assignee"] = forms.ChoiceField(
                    label="Assignee",
                    required=False,
                    choices=[("", "Unassigned")] + [
                        (option, option) for option in assignee_select_options
                    ],
                    widget=forms.Select(attrs={"class": "form-select"}),
                )
