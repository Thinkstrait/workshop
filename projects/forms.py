from decimal import Decimal

from django import forms

from custom.models import TaskType
from people.forms import email_field
from people.models import Team, User
from workshop.forms import (
    BaseForm,
    LongTextField,
    day_field,
    percent_field,
    text_field,
    version_field,
)
from workshop.says import later, say

from .access import listed_projects, visible_projects
from .models import WEEKDAYS, Holiday, Project, Role
from .tree import inside


class ProjectForm(BaseForm):
    name = text_field(later("Name"), later("A project needs a name."))
    description = LongTextField(label=later("Description"), required=False)
    parent = forms.ModelChoiceField(
        label=later("Belongs to"),
        queryset=Project.objects.none(),
        to_field_name="key",
        required=False,
        empty_label=later("— no other project —"),
        error_messages={"invalid_choice": later("The project can't be put inside that one.")},
    )
    public = forms.BooleanField(
        label=later("Public"),
        required=False,
        help_text=later("Everybody who is signed in can see it. Otherwise only its members can."),
    )

    def __init__(self, *args, user, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = listed_projects(user)
        if project:
            if project.parent_id:  # perhaps a template; it can stay
                choices |= visible_projects(user).filter(pk=project.parent_id)
            within = [p.pk for p in inside(project, Project.objects.all())]
            choices = choices.exclude(pk__in=[project.pk, *within])
        self.fields["parent"].queryset = choices


class KeyField(forms.RegexField):
    """The key of a new project"""

    def __init__(self):
        super().__init__(
            label=later("Key"),
            regex=r"\A[A-Z][A-Z0-9]*\Z",
            max_length=20,
            strip=True,
            help_text=later("Short, in capitals, like HALL. It can't be changed later."),
            error_messages={
                "required": later("A project needs a key."),
                "invalid": later(
                    "The key can only have the capitals A to Z and digits, a letter first."
                ),
                "max_length": later("The key can have at most 20 characters."),
            },
        )

    def to_python(self, value):
        return super().to_python(value).upper()


def clean_key_of(form):
    """As the method clean_key of a form"""
    key = form.cleaned_data["key"]
    if Project.objects.filter(key=key).exists():
        raise forms.ValidationError(say("There is already a project with the key {key}.", key=key))
    return key


class NewProjectForm(ProjectForm):
    key = KeyField()
    field_order = ["name", "key"]

    clean_key = clean_key_of


class ProjectSettingsForm(ProjectForm):
    version = version_field()
    use_type = forms.ModelMultipleChoiceField(
        label=later("Types of tasks"),
        queryset=TaskType.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=later("New tasks can only have a type that is ticked. The others keep theirs."),
    )
    # The types that the page showed: only for them does "not ticked" mean anything.
    types_shown = forms.CharField(required=False, widget=forms.HiddenInput)
    works_on = forms.MultipleChoiceField(
        label=later("Works on"),
        choices=WEEKDAYS,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=later(
            "On other days, and on holidays, no task can begin or end. After a change the tasks stay where they are, until somebody presses “plan again” on the timeline."
        ),
    )
    days_shown = forms.CharField(required=False, widget=forms.HiddenInput)  # in the same way
    surcharge = percent_field(
        later("Surcharge on invoices (percent)"),
        help_text=later(
            "On the cost of the hours and on all other costs. The client doesn't see it."
        ),
    )
    tax = percent_field(
        later("Tax (percent)"), help_text=later("0 if there is none on the invoices.")
    )
    client_address = LongTextField(
        label=later("Address of the client"),
        required=False,
        rows=4,
        max_length=1000,
        help_text=later("Stands on the invoices."),
        error_messages={
            "max_length": later("Address of the client: at most 1000 characters, please.")
        },
    )

    template = forms.BooleanField(
        label=later("Template"),
        required=False,
        help_text=later(
            "New projects can be made from it. It is in no list, search or report any more."
        ),
    )
    template_shown = forms.CharField(required=False, widget=forms.HiddenInput)

    FOR_INVOICES = ["surcharge", "tax", "client_address"]

    def __init__(self, *args, user, project, initial, **kwargs):
        self.types = list(TaskType.objects.all())
        self.unused = set(project.unused_types.all())
        initial |= {
            "use_type": [t.pk for t in self.types if t not in self.unused],
            "types_shown": " ".join(str(t.pk) for t in self.types),
            "works_on": list(project.works_on),
            "days_shown": "1",
            "template": project.is_template,
            "template_shown": "1",
        } | {name: getattr(project, name) for name in self.FOR_INVOICES}
        self.project = project
        self.works_on = project.works_on
        super().__init__(*args, user=user, project=project, initial=initial, **kwargs)
        if not user.is_admin:
            del self.fields["template"], self.fields["template_shown"]

    def clean(self):
        values = super().clean()
        shown = values.get("types_shown", "").split()
        shown = {t for t in self.types if str(t.pk) in shown}
        self.unused = (self.unused - shown) | (shown - set(values.get("use_type", ())))
        if self.unused.issuperset(self.types):
            self.add_error("use_type", say("A project needs at least one type of tasks."))
        if "works_on" not in self.errors and (values.get("works_on") or values.get("days_shown")):
            self.works_on = "".join(sorted(values["works_on"]))
            if not self.works_on:
                self.add_error(
                    "works_on", say("A project has to work on at least one day of the week.")
                )
        if not values.get("template") and not values.get("template_shown"):
            values["template"] = self.project.is_template
        for name in self.FOR_INVOICES:  # not sent is not the same as empty
            if name not in self.data:
                values[name] = getattr(self.project, name)
        if "surcharge" in values and values["surcharge"] is None:
            values["surcharge"] = Decimal(0)
        if "tax" in values and values["tax"] is None:
            self.add_error("tax", say("Enter the tax in percent, 0 if there is none."))
        return values


class HolidayForm(BaseForm):
    day = day_field(later("Day"), later("A holiday needs a day."))
    name = text_field(later("Name"), later("A holiday needs a name."), max_length=100)

    def clean_day(self):
        day = self.cleaned_data["day"]
        if there := Holiday.objects.filter(day=day).first():
            raise forms.ValidationError(
                say("{day} is a holiday already: “{name}”.", day=day, name=there.name)
            )
        return day


class TeamRoleForm(BaseForm):
    team = forms.ModelChoiceField(
        label=later("Team"),
        queryset=Team.objects.all(),
        empty_label=later("— choose —"),
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Choose a team.")),
    )
    team_role = forms.ChoiceField(
        label=later("Role"),
        choices=Role,
        initial=Role.WORKER,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose a role for the team.")
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["team"].label_from_instance = lambda team: team.name


class MemberForm(BaseForm):
    email = email_field(later("Enter the e-mail address of the person."))
    role = forms.ChoiceField(label=later("Role"), choices=Role, initial=Role.WORKER)

    def __init__(self, *args, project, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project
        self.fields["email"].widget.attrs.update(list="people", autocomplete="off")

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        self.person = User.objects.staff().filter(email=email).first()
        if self.person is None:
            raise forms.ValidationError(say("Nobody has signed up with this e-mail address."))
        if self.person.locked and not self.project.memberships.filter(user=self.person).exists():
            raise forms.ValidationError(
                say("The account of {name} is locked.", name=self.person.name)
            )
        return email
