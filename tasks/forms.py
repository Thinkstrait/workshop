from datetime import timedelta

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.html import format_html

from custom.forms import NamedField
from custom.models import Kind, Status, TaskType, all_fields, find, read_number
from custom.steps import fixed_fields, possible
from people.models import User, choice_labels
from projects.access import teams_that_work
from projects.models import WEEKDAYS, WORKING_ROLES
from projects.workdays import workdays_of
from workshop.forms import (
    BaseForm,
    DayInput,
    LongTextField,
    NumberInput,
    day_field,
    text_field,
    version_field,
)
from workshop.says import comma, is_german, later, say, shown, word

from .columns import COMPARISONS
from .fields import (
    CALCULATED,
    DAYS_LABEL,
    LABELS,
    TEAM,
    as_text,
    days_of,
    entries_of,
    key_of,
    labels_of,
    number_in,
    value_of,
)
from .milestones import usable_in
from .models import POINTS, Milestone, Priority, Relation, Repeat, Stretch, Task
from .services import cannot_leave, fixed_reason


def _choice(label, choices, **kwargs):
    return forms.ChoiceField(
        label=label,
        choices=choices,
        error_messages={
            "required": later("{label}: choose one.", label=label),
            "invalid_choice": later("{label}: choose one from the list.", label=label),
        },
        **kwargs,
    )


MARKDOWN = later(
    "Markdown, like **bold** or - for a list. [[Lime plaster]] links to a page of the wiki, #12 to a task."
)
MENTION = later("{MARKDOWN} @ and a name tells that person.", MARKDOWN=MARKDOWN)


class AmountField(forms.DecimalField):
    """Also understands a comma, like 2,5"""

    def to_python(self, value):
        return super().to_python(value.replace(",", ".") if isinstance(value, str) else value)


class TaskNumberField(forms.CharField):
    """The number of a task, as a whole number."""

    def __init__(self, **kwargs):
        attrs = {"inputmode": "numeric", "autocomplete": "off"}
        super().__init__(widget=forms.TextInput(attrs=attrs), **kwargs)

    def clean(self, value):
        text = super().clean(value)
        if not text:
            return None
        number = number_in(text)
        if number is None:
            raise forms.ValidationError(
                say("{label}: enter the number of a task, like 12.", label=self.label)
            )
        return number


class PersonField(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        super().__init__(queryset=User.objects.none(), required=False, **kwargs)

    def offer(self, people):
        self.queryset = people
        self.labels = choice_labels(people)

    def label_from_instance(self, person):
        return self.labels[person.pk]


class AssigneeField(forms.ChoiceField):
    """Its value is the person or the team itself."""

    def offer(self, people, teams, empty=later("— nobody —")):
        self.found = {key_of(one): one for one in (*people, *teams)}
        self.labels = labels_of(people, teams)
        self.choices = [("", empty), *self.labels.items()]

    def clean(self, value):
        return self.found.get(super().clean(value))


class YesNo(forms.CheckboxInput):
    """Sends "no" when it isn't ticked. So it differs from a page that didn't have it at all."""

    def __init__(self, attrs):
        super().__init__(attrs, check_test=lambda value: value == "yes")

    def format_value(self, value):
        return "yes"

    def value_from_datadict(self, data, files, name):
        return data.get(name)

    def render(self, name, value, attrs=None, renderer=None):
        box = super().render(name, value, attrs, renderer)
        if attrs and attrs.get("disabled"):
            return box
        return format_html('<input type="hidden" name="{}" value="no">{}', name, box)


class YesNoField(forms.Field):
    def __init__(self, **kwargs):
        super().__init__(widget=YesNo({}), required=False, **kwargs)

    def clean(self, value):
        return value == "yes"


class OwnField(forms.Field):
    """One of the administrator's fields. now: the raw value that the task has."""

    def __init__(self, own, now):
        attrs = {"data-testid": "field", "data-field": own.name}
        if own.kind == Kind.YES_NO:
            widget = YesNo(attrs)
        elif own.kind == Kind.CHOICE:
            entries = [e.name for e in own.entry_list if e.active or e.raw == now]
            widget = forms.Select(
                attrs,
                [
                    ("", "–"),
                    *((name, word(name) if own.kind == Kind.YES_NO else name) for name in entries),
                ],
            )
        elif own.kind == Kind.DATE:
            widget = DayInput(attrs)
        else:
            widget = (
                NumberInput(attrs, places=6) if own.kind == Kind.NUMBER else forms.TextInput(attrs)
            )
        super().__init__(
            label=own.shown,
            initial=own.show(now),
            widget=widget,
            help_text=own.hint,
            required=False,
        )
        self.own, self.now = own, now

    def clean(self, typed):
        """A field that the page didn't have (it could be new) stays as it is."""
        raw = self.own.read(self.initial if typed is None else typed, self.now)
        if self.own.required and not raw and self.own.kind != Kind.YES_NO:
            raise forms.ValidationError(
                say("{name}: this has to be filled in.", name=self.own.shown)
            )
        return raw

    def bound_data(self, data, initial):
        return initial if data is None else data


IN_STORE = later("— in the store —")


class MilestoneField(forms.Field):
    """Chosen by its number. A name is understood as well, if there is only one with it."""

    widget = forms.Select

    def offer(self, milestones, understood, empty):
        """understood: if one of these is sent instead, tasks.services says why it can't be."""
        self.understood = list(understood)
        names = [milestone.name for milestone in milestones]
        self.labels = {
            str(m.pk): m.name if names.count(m.name) == 1 else f"{m.name} ({shown(m.day)})"
            for m in milestones
        }
        self.widget.choices = [("", empty), *self.labels.items()]

    def clean(self, value):
        value = (value or "").strip()
        if not value:
            return None
        named = [m for m in self.understood if m.name.casefold() == value.casefold()]
        found = [m for m in self.understood if str(m.pk) == value] or named
        if len(found) != 1:
            raise forms.ValidationError(say("{label}: choose one from the list.", label=self.label))
        return found[0]


class TaskForm(BaseForm):
    title = text_field(LABELS["title"], later("A task needs a title."), max_length=250)
    description = LongTextField(label=LABELS["description"], required=False, help_text=MENTION)
    type = NamedField(label=LABELS["type"])
    priority = _choice(LABELS["priority"], Priority, initial=Priority.NORMAL)
    assignee = AssigneeField(
        label=LABELS["assignee"],
        required=False,
        error_messages={
            "invalid_choice": later(
                "A task can only be given to a manager or worker of the project, or to a team in which everybody is one."
            )
        },
    )
    parent = TaskNumberField(label=LABELS["parent"], required=False)
    start = day_field(LABELS["start"])
    due = day_field(LABELS["due"])
    # Another way to enter the last day. It never gets into the cleaned values.
    days = forms.IntegerField(
        label=DAYS_LABEL,
        required=False,
        min_value=1,
        max_value=9999,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("{DAYS_LABEL}: enter a whole number from 1 to 9999.", DAYS_LABEL=DAYS_LABEL),
        ),
    )
    # What the page showed: with a new holiday there are fewer days, but nobody has typed that.
    days_seen = forms.CharField(
        required=False, widget=forms.HiddenInput(attrs={"autocomplete": "off"})
    )
    estimate = AmountField(
        label=LABELS["estimate"],
        required=False,
        min_value=0,
        max_digits=8,
        decimal_places=2,
        widget=NumberInput(),
        error_messages={
            "invalid": later("The estimate must be a number of hours, like 8 or 2.5."),
            "min_value": later("The estimate can't be less than 0 hours."),
            "max_digits": later("The estimate is too large."),
            "max_whole_digits": later("The estimate is too large."),
            "max_decimal_places": later(
                "The estimate can have at most two digits after the point."
            ),
        },
    )
    percent = forms.IntegerField(
        label=LABELS["percent"],
        required=False,
        initial=0,
        min_value=0,
        max_value=100,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("Percent must be a whole number from 0 to 100."),
        ),
    )
    points = forms.TypedChoiceField(
        label=LABELS["points"],
        choices=[("", "–"), *((str(size), str(size)) for size in POINTS)],
        coerce=int,
        empty_value=None,
        required=False,
        error_messages={"invalid_choice": later("Points: choose 0, 1, 2, 3, 5, 8, 13 or nothing.")},
    )
    stretch = NamedField(label=LABELS["stretch"], required=False)
    milestone = MilestoneField(label=LABELS["milestone"], required=False)
    client_text = LongTextField(
        label=LABELS["client_text"],
        required=False,
        rows=2,
        max_length=1000,
        help_text=later(
            "What clients read about it, on their own pages and on the page “what we've done” of the milestone. There, they read the title without it."
        ),
        error_messages={
            "max_length": later(
                "{client_text}: at most 1000 characters, please.", client_text=LABELS["client_text"]
            )
        },
    )

    for_clients = YesNoField(
        label=LABELS["for_clients"],
        help_text=later(
            "Title, text for the client, last day and the status in simple words, as soon as the project shows tasks to its clients. Nothing else of the task."
        ),
    )

    def __init__(self, data=None, *, project, manage, task=None, initial=None):
        """manage: whether the person is a manager of the project and sees all fields."""
        self.project, self.task = project, task
        types = TaskType.objects.exclude(unused_in=project)
        if task:  # it keeps its type, even if the project doesn't use it any more
            types = TaskType.objects.filter(Q(pk__in=types) | Q(pk=task.type_id))
        self.types = list(types)
        typed = (initial if data is None else data) or {}
        self.type = find(self.types, typed.get("type") or "") or (
            task.type if task else self.types[0]
        )
        initial = {**(initial or {}), "type": self.type.name}
        if not task:
            initial.setdefault("description", self.type.text)
        super().__init__(data, initial=initial)
        self.fields["type"].offer(self.types)
        # A finished one can't be chosen, but what was finished in it stays there.
        self.fields["stretch"].offer(
            project.stretches.filter(
                Q(finished_at=None) | Q(pk=task.stretch_id) if task else Q(finished_at=None)
            ),
            empty=IN_STORE,
        )

        # Also this one stays when it is closed, or not for this project any more.
        usable = usable_in(project)
        if task and task.milestone:
            usable = usable | Milestone.objects.filter(pk=task.milestone_id)
        usable = list(usable.distinct())
        self.fields["milestone"].offer(
            [m for m in usable if not m.closed or (task and m.pk == task.milestone_id)],
            understood=usable,
            empty=say("— none —"),
        )

        # Whoever has the task now stays possible, even if they have left the project since:
        # correcting the title must not take the task away from them.
        allowed = Q(
            is_active=True,
            pk__in=project.members.filter(role__in=WORKING_ROLES).values("user"),
        )
        teams = teams_that_work([project.pk])[project.pk]
        if task and task.team and task.team not in teams:
            teams = [*teams, task.team]
        self.fields["assignee"].offer(
            User.objects.filter(allowed | Q(pk=task.assignee_id) if task else allowed), teams
        )
        self._add_own_fields(manage)

    # The administrator's fields. The form has those of all types that can be chosen, so that the
    # page can change them at once; only those of the chosen type count when it is saved.

    def _add_own_fields(self, manage):
        now = dict(self.task.values.values_list("field", "raw")) if self.task else {}
        self.own, self.own_unseen = [], {}
        for own in all_fields():
            if not own.in_project(self.project.pk) or not any(
                own.in_type(t.pk) for t in self.types
            ):
                continue
            # From the start: in a new task, or when a task gets a type that brings the field.
            is_new = not self.task or not own.in_type(self.task.type_id)
            raw = now.get(own.pk, own.from_start if is_new else "")
            if not own.seen_by(manage):
                if own.pk not in now and raw:
                    self.own_unseen[own] = raw
                continue
            self.own.append(own)
            if not own.calculated:
                self.fields[own.key] = OwnField(own, raw)
        self.tidy()

    def own_parts(self):
        """The fields as they are on the page; "here": the chosen type has it."""
        for own in self.own:
            part = {"own": own, "here": own.in_type(self.type.pk)}
            if own.calculated:
                part["text"] = self._result(own)
            else:
                part["bound"] = self[own.key]
            yield part

    def _result(self, own):
        def number(field):
            if field.key not in self.fields or not field.in_type(self.type.pk):
                return None
            return read_number(self[field.key].value() or "")

        return comma(own.calculate(number(own.first), number(own.second)))

    def types_setup(self):
        """For app.js: what changes with the type."""
        return {
            t.name: {
                "fields": [own.key for own in self.own if own.in_type(t.pk)],
                "text": None if self.task else t.text,
            }
            for t in self.types
        }

    def _take_own_values(self, values):
        """Puts {field: raw value} into self.own_values."""
        kind = values.get("type") or self.type
        self.own_values = {f: raw for f, raw in self.own_unseen.items() if f.in_type(kind.pk)}
        for own in self.own:
            if own.calculated:
                continue
            if not own.in_type(kind.pk):
                self.errors.pop(own.key, None)
            elif own.key in values:
                self.own_values[own] = values[own.key]
            values.pop(own.key, None)

    def clean_parent(self):
        number = self.cleaned_data["parent"]
        if number is None:
            return None
        parent = Task.objects.filter(project=self.project, pk=number).first()
        if parent is None:
            raise forms.ValidationError(
                say("Parent task: there is no task {number} in this project.", number=number)
            )
        return parent

    def clean_percent(self):
        return self.cleaned_data["percent"] or 0

    def clean(self):
        values = super().clean()
        self._take_own_values(values)
        self._use_days(values)
        start, due = values.get("start"), values.get("due")
        if start and due and due < start:
            self.add_error("due", say("The last day can't be before the first day."))
        return values

    def _use_days(self, values):
        """The length counts when it was changed, unless the last day was changed as well."""
        days = values.pop("days", None)
        values.pop("days_seen", None)
        if "days" not in self.data or {"days", "start", "due"} & self.errors.keys():
            return
        if self.fields["days"].disabled or as_text(days) == self.seen_days():
            return
        if values["due"] and values["due"] != (self.task and self.task.due):
            return
        if days is None:
            values["due"] = None
        elif not values["start"]:
            self.add_error(
                "days", say("{DAYS_LABEL}: this needs a first day as well.", DAYS_LABEL=DAYS_LABEL)
            )
        else:
            try:
                values["due"] = workdays_of(self.project).last_of(values["start"], days)
            except OverflowError:
                self.add_error("days", say("The last day would be out of the calendar."))

    def seen_days(self):
        return self.data.get("days_seen", self.initial.get("days") or "")


class EditTaskForm(TaskForm):
    status = NamedField(label=LABELS["status"])
    step_comment = LongTextField(
        label=later("Comment for the step"),
        required=False,
        rows=2,
        help_text=later("For example why the task is waiting. It is kept with the other comments."),
    )
    skill_reason = text_field(
        later("Reason, if somebody gets it without the skills"),
        max_length=500,
        help_text=later("Only for that; otherwise it stays empty. It is kept in the history."),
    )
    version = version_field()

    def __init__(self, data=None, *, task, rights, entries=None):
        days = as_text(days_of(task))
        self.now = entries_of(task) | {"version": task.version, "days": days, "days_seen": days}
        super().__init__(
            data,
            initial=self.now | (entries or {}),
            project=task.project,
            manage=rights.manage,
            task=task,
        )
        self.rights = rights
        if not (rights.manage and task.needed_skills.exists()):
            del self.fields["skill_reason"]
        self.steps = possible(task.type_id, task.status, rights)
        statuses = [status for status, _ in self.steps]
        self.fields["status"].offer(statuses, understood=Status.objects.all())
        if not find(statuses, self.initial["status"]):
            self.initial["status"] = self.now["status"]
        self.calculated = CALCULATED if task.subtasks.exists() else []
        # What can't be typed: {name of the field in the form: why}
        fixed = fixed_fields(task.type_id, task.status_id)
        labels = LABELS | {own.key: own.shown for own in self.own if own.in_type(task.type_id)}
        self.locked = {
            name: fixed_reason(label, task.status)
            for name, label in labels.items()
            if name in fixed and name in self.fields
        }
        self.fixed_names = [labels[name] for name in self.locked]
        self.locked |= {
            name: say(
                "{LABELS}: this is calculated from the subtasks and can't be typed.",
                LABELS=LABELS[name],
            )
            for name in self.calculated
        }
        if self.calculated:
            self.locked["days"] = say(
                "{DAYS_LABEL}: this is calculated and can't be typed.", DAYS_LABEL=DAYS_LABEL
            )
        elif "due" in self.locked:
            self.locked["days"] = fixed_reason(DAYS_LABEL, task.status)
        self.closed_milestone = task.milestone and task.milestone.closed
        if self.closed_milestone:
            self.locked["milestone"] = cannot_leave(task.milestone)
        for name in self.locked:
            self.fields[name].disabled = True

    def planned_days(self):
        """The length that the task had when its days were set, if it has another one by now"""
        length = self.task.length
        if not self.calculated and length and as_text(length) != self.now["days"]:
            return length
        return None

    def demands(self):
        """[(status, what the step to it demands)], for the hint below the form"""
        for status, ways in self.steps:
            demands = min((self._demands_of(step) for step in ways), key=len, default=[])
            if demands:
                yield status, demands

    def _demands_of(self, step):
        """In the same way as the check in tasks.services"""
        found = [say("a different person than for the present status")] if step.other_person else []
        if self.rights.is_admin:
            return found
        if step.need_comment:
            found.append(say("a comment"))
        if step.builtin:
            found.append(f"“{LABELS[step.builtin]}”")
        if step.own and step.own.applies(self.task.type_id, self.task.project_id):
            seen = step.own.seen_by(self.rights.manage)
            found.append(f"“{step.own}”" if seen else say("a field that only managers can see"))
        return found

    def clean(self):
        values = super().clean()
        for name in (
            "points",
            "stretch",
            "milestone",
            "client_text",
            "for_clients",
        ):  # not sent is not the same as empty
            if name not in self.data:
                values[name] = getattr(self.task, name)
        done = values.get("status") and values["status"].pk == Status.DONE
        for name, reason in self.locked.items():
            values.pop(name, None)
            self.errors.pop(name, None)  # what the system or old rules made can break new ones
            if self._differs(name) and not (done and name == "percent"):
                self.add_error(name, reason)
        self.own_values = {
            own: raw for own, raw in self.own_values.items() if own.key not in self.locked
        }
        if done:
            self.errors.pop("percent", None)
            values["percent"] = 100
        return values

    def _differs(self, name):
        """Was something else sent for a locked field? Browsers don't send it at all."""
        field = self.fields[name]
        own = isinstance(field, OwnField)
        if name == "days":
            return self.data.get(name, self.seen_days()).strip() != self.seen_days()
        shown = field.initial if own else self.now[name]
        if self.data.get(name, shown) == shown:
            return False
        try:
            if own:
                return field.own.read(self.data[name], field.now) != field.now
            return field.clean(self.data[name]) != value_of(self.task, name)
        except forms.ValidationError:
            return True


class StretchForm(BaseForm):
    name = text_field(later("Name"), later("A stretch needs a name."), max_length=100)
    first = day_field(later("First day"), later("A stretch needs a first day."))
    last = day_field(later("Last day"), later("A stretch needs a last day."))

    def __init__(self, data=None, *, project, stretch=None):
        self.project, self.stretch = project, stretch
        self.others = list(project.stretches.exclude(pk=stretch and stretch.pk))
        if stretch:
            initial = {"name": stretch.name, "first": stretch.first, "last": stretch.last}
        else:  # two weeks, right after all others
            after = [other.last + timedelta(days=1) for other in self.others]
            first = max([timezone.localdate(), *after])
            initial = {"first": first, "last": first + timedelta(days=13)}
        super().__init__(data, initial=initial)

    def clean_name(self):
        name = self.cleaned_data["name"]
        if any(name.casefold() == other.name.casefold() for other in self.others):
            raise forms.ValidationError(
                say("There is already a stretch “{name}” in this project.", name=name)
            )
        return name

    def clean(self):
        values = super().clean()
        first, last = values.get("first"), values.get("last")
        if first and last and last < first:
            self.add_error("last", say("The last day can't be before the first day."))
        elif first and last:
            for other in self.others:
                if first <= other.last and other.first <= last:
                    self.add_error(
                        "first",
                        say(
                            "These days overlap with “{other}” ({days_text}).",
                            other=other,
                            days_text=other.days_text,
                        ),
                    )
        return values

    def save(self):
        values = self.cleaned_data
        stretch = self.stretch or Stretch(project=self.project, name=values["name"])
        stretch.rename(values["name"])
        stretch.first, stretch.last = values["first"], values["last"]
        stretch.save()
        return stretch


class MilestoneForm(BaseForm):
    """For a new one, or to change one: then also with the reason for another day."""

    name = text_field(later("Name"), later("A milestone needs a name."))
    day = day_field(later("Day"), later("A milestone needs a day."))
    amount = AmountField(
        label=later("Amount (euros)"),
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=2,
        widget=NumberInput(),
        help_text=later("Due when the milestone is closed. Only managers see it."),
        error_messages={
            "invalid": later("The amount must be a number of euros, like 12500 or 99.50."),
            "min_value": later("The amount can't be less than 0 euros."),
            "max_digits": later("The amount is too large."),
            "max_whole_digits": later("The amount is too large."),
            "max_decimal_places": later("The amount can have at most two digits after the point."),
        },
    )
    description = LongTextField(label=later("Description"), required=False, rows=4)
    for_inside = forms.BooleanField(
        label=later("Projects inside this project can use it too"), required=False
    )
    move_tasks = forms.BooleanField(
        label=later("If the day changes: move the open tasks by the same number of days"),
        required=False,
    )
    reason = LongTextField(
        label=later("Reason for another day"),
        required=False,
        rows=2,
        help_text=later("Has to be given when the day gets later. It is kept in the history."),
    )
    version = version_field()

    FIELDS = ["name", "day", "amount", "description", "for_inside"]

    def __init__(self, data=None, *, project, milestone=None):
        self.project, self.milestone = project, milestone
        initial = {}
        if milestone:
            initial = {name: getattr(milestone, name) for name in [*self.FIELDS, "version"]}
            initial["amount"] = milestone.amount_text.removesuffix(" €")
        super().__init__(data, initial=initial)
        if not milestone:
            del self.fields["move_tasks"], self.fields["reason"], self.fields["version"]

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = self.project.milestones.exclude(pk=self.milestone and self.milestone.pk)
        if name.casefold() in (o.casefold() for o in others.values_list("name", flat=True)):
            raise forms.ValidationError(
                say("There is already a milestone “{name}” in this project.", name=name)
            )
        return name

    def values(self):
        return {name: self.cleaned_data[name] for name in self.FIELDS}


class CloseMilestoneForm(BaseForm):
    move_open_to = MilestoneField(label=later("Move open tasks to"), required=False)

    def __init__(self, data=None, *, milestone):
        super().__init__(data)
        others = usable_in(milestone.project).exclude(pk=milestone.pk)
        offered = [other for other in others if not other.closed]
        self.fields["move_open_to"].offer(
            offered, understood=others, empty=say("— don't move any —")
        )


class PlanForm(BaseForm):
    plan_name = text_field(
        later("Save the plan as"), later("Give the plan a name first."), max_length=100
    )

    def __init__(self, data=None, *, project):
        self.project = project
        super().__init__(data)
        self.fields["plan_name"].widget.attrs["placeholder"] = say("Contract")

    def clean_plan_name(self):
        name = self.cleaned_data["plan_name"]
        names = self.project.saved_plans.values_list("name", flat=True)
        if name.casefold() in (other.casefold() for other in names):
            raise forms.ValidationError(say("There is already a saved plan “{name}”.", name=name))
        return name


class RelationForm(BaseForm):
    """Reads as a sentence: this task ... the other one."""

    # What the person chooses: (kind, whether this task is the first of the two)
    SIDES = {
        "blocks": (Relation.Kind.BLOCKS, True),
        "blocked by": (Relation.Kind.BLOCKS, False),
        "follows": (Relation.Kind.FOLLOWS, False),
        "followed by": (Relation.Kind.FOLLOWS, True),
    }

    relation = _choice(later("This task"), [(side, later(side)) for side in SIDES])
    other = TaskNumberField(
        label=later("Other task"),
        error_messages={"required": later("Enter the number of the other task.")},
    )
    gap = forms.IntegerField(
        label=later("Gap (days)"),
        required=False,
        min_value=0,
        max_value=9999,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("The gap must be a whole number of days, 0 or more (at most 9999)."),
        ),
    )

    def clean(self):
        values = super().clean()
        if values.get("gap") and "block" in values.get("relation", ""):
            self.add_error("gap", say("A gap is only possible with “follows” and “followed by”."))
        return values


class CheckPointForm(BaseForm):
    check_text = text_field(
        later("New point"), later("Write what the point is about first."), max_length=500
    )


class CommentForm(BaseForm):
    comment = LongTextField(
        label=later("Comment"),
        rows=3,
        help_text=MENTION,
        error_messages={"required": later("Write something first.")},
    )
    comment_for_client = forms.BooleanField(
        label=later("For the client"),
        required=False,
        help_text=later(
            "It goes out as soon as you add it. Without the tick it stays with us for good."
        ),
    )


class EditCommentForm(BaseForm):
    comment_text = LongTextField(
        label=later("Comment"),
        help_text=MENTION,
        error_messages={"required": later("A comment can't be empty.")},
    )


class FileForm(BaseForm):
    file = forms.FileField(
        label=later("File"),
        max_length=255,
        allow_empty_file=True,
        error_messages={
            "required": later("Choose a file first."),
            "max_length": later("The name of the file is too long."),
        },
    )


NOBODY = "nobody"


class ColumnNames(forms.TextInput):
    """Shows the names of the columns as this person reads them; both ways are understood."""

    def format_value(self, value):
        if not value or not is_german():
            return super().format_value(value)
        return ",".join(column.shown for column in self.columns.read(value)[0])


class ListForm(BaseForm):
    """Above a list of tasks: which tasks, which columns, in which order. The entries come from
    tasks.lists.Scope.understand, so whatever makes no sense isn't there any more."""

    status = forms.ChoiceField(
        label=later("Status"),
        widget=forms.Select(attrs={"data-testid": "filter-status"}),
    )
    type = forms.ChoiceField(
        label=later("Type"),
        required=False,
        widget=forms.Select(attrs={"data-testid": "filter-type"}),
    )
    assignee = forms.ChoiceField(
        label=later("Assigned to"),
        required=False,
        widget=forms.Select(attrs={"data-testid": "filter-assignee"}),
    )
    search = forms.CharField(
        label=later("Word"), required=False, widget=forms.TextInput(attrs={"type": "search"})
    )
    filter_field = forms.ChoiceField(label=later("Field"), required=False)
    filter_value = forms.CharField(
        label=later("Has the value"),
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    with_inside = forms.BooleanField(label=later("With the projects inside"), required=False)
    columns = forms.CharField(
        label=later("Columns"),
        required=False,
        widget=ColumnNames(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )
    group = forms.ChoiceField(label=later("Group by"), required=False)

    def __init__(self, entries, *, scope, groups):
        super().__init__(entries)
        self.fields["columns"].widget.columns = scope.columns
        self.fields["status"].choices = [
            ("open", say("open")),
            ("all", say("all")),
            *((status.name, status.shown) for status in scope.statuses),
        ]
        self.fields["assignee"].choices = [
            ("", say("everybody")),
            *labels_of(scope.people, scope.teams).items(),
            (NOBODY, say("— nobody —")),
        ]
        self.types = scope.types
        self.fields["type"].choices = [
            ("", say("all types")),
            *((t.name, t.shown) for t in self.types),
        ]
        self.own_fields = {own.name: own for own in scope.own_fields}
        self.fields["filter_field"].choices = [
            ("", ""),
            *((name, own.shown) for name, own in self.own_fields.items()),
        ]
        if not self.own_fields:
            del self.fields["filter_field"], self.fields["filter_value"]
        if not scope.within:
            del self.fields["with_inside"]
        self.fields["group"].choices = [
            ("", say("— no group —")),
            *((name, word("person" if name == "assignee" else name)) for name in groups),
        ]
        names = [(name, scope.columns.by_name[name].shown) for name in scope.columns.names]
        for i in (1, 2):
            label = say("Sort by") if i == 1 else say("then by")
            self._add(f"sort_{i}", forms.ChoiceField(label=label, choices=[("", "–"), *names]))
            self._add(f"down_{i}", forms.BooleanField(label=say("down")))
        for i in (1, 2, 3):
            self._add(
                f"field_{i}",
                forms.ChoiceField(label=say("Filter {i}", i=i), choices=[("", "–"), *names]),
            )
            self._add(
                f"is_{i}",
                forms.ChoiceField(
                    label=say("Comparison"), choices=[(c, word(c)) for c in COMPARISONS]
                ),
            )
            self._add(f"value_{i}", forms.CharField(label=say("Value")))
            self.fields[f"value_{i}"].widget.attrs["autocomplete"] = "off"
        self.is_valid()

    def _add(self, name, field):
        field.required = False
        field.widget.is_required = False
        field.widget.attrs["data-testid"] = name.replace("_", "-")
        self.fields[name] = field

    def sorts(self):
        return [(self[f"sort_{i}"], self[f"down_{i}"]) for i in (1, 2)]

    def filters(self):
        return [(self[f"field_{i}"], self[f"is_{i}"], self[f"value_{i}"]) for i in (1, 2, 3)]

    def apply(self, tasks, also_closed=False):
        """also_closed: another filter decides about the status, so "open" doesn't count."""
        chosen = self.cleaned_data
        status = chosen.get("status") or "open"
        if status == "open":
            tasks = tasks if also_closed else tasks.open()
        elif status != "all":
            tasks = tasks.filter(status__name=status)
        if chosen.get("type"):
            tasks = tasks.filter(type=find(self.types, chosen["type"]))
        if chosen.get("assignee") == NOBODY:
            tasks = tasks.filter(assignee=None, team=None)
        elif chosen.get("assignee", "").startswith(TEAM):
            tasks = tasks.filter(team=chosen["assignee"].removeprefix(TEAM))
        elif chosen.get("assignee"):
            tasks = tasks.filter(assignee=chosen["assignee"])
        return tasks

    def wanted(self):
        """(field, what its value has to fit), or None"""
        own = self.own_fields.get(self.cleaned_data.get("filter_field"))
        value = self.cleaned_data.get("filter_value")
        return (own, value) if own and value else None

    def suggestions(self):
        """What can be chosen as the value: [(field, names)]"""
        for own in self.own_fields.values():
            if names := suggested(own):
                yield own, names


def suggested(own):
    if own.kind == Kind.CHOICE:
        return [entry.name for entry in own.entry_list]
    return [word("yes"), word("no")] if own.kind == Kind.YES_NO else []


class ViewForm(BaseForm):
    """To save what the list shows now."""

    view_name = text_field(
        later("Save this view as"), later("Give the view a name first."), max_length=100
    )
    shared = forms.BooleanField(label=later("for everybody"), required=False)
    first_view = forms.BooleanField(label=later("everybody sees it first"), required=False)

    def __init__(self, *args, can_share, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_share:
            del self.fields["shared"], self.fields["first_view"]

    def clean(self):
        values = super().clean()
        if values.get("first_view") and not values.get("shared"):
            self.add_error(
                "first_view", say("Only a view for everybody can be the one seen first.")
            )
        return values


class PickedForm(BaseForm):
    """What to change in all tasks that are ticked. Whatever stays empty isn't changed."""

    LEAVE = later("— no change —")

    set_status = NamedField(label=later("Status"), required=False)
    set_assignee = forms.ChoiceField(
        label=later("Assigned to"),
        required=False,
        error_messages={"invalid_choice": later("Assigned to: choose somebody from the list.")},
    )
    set_priority = _choice(later("Priority"), [("", LEAVE), *Priority.choices], required=False)
    set_due = day_field(later("Last day"))
    move_days = forms.IntegerField(
        label=later("Move by days"),
        required=False,
        min_value=-9999,
        max_value=9999,
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": later("7 or -7")}),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("Move by days: enter a whole number of days, like 7, or -7 for earlier."),
        ),
    )

    def __init__(self, data=None, *, scope):
        super().__init__(data)
        self.fields["set_status"].offer(scope.statuses, empty=self.LEAVE)
        self.fields["set_assignee"].choices = [
            ("", self.LEAVE),
            *labels_of(scope.workers, scope.working_teams).items(),
            (NOBODY, say("— nobody —")),
        ]

    def clean(self):
        values = super().clean()
        if values.get("set_due") and values.get("move_days"):
            self.add_error("move_days", say("Enter either a last day or by how many days to move."))
        if not self.errors and not any(values.values()):
            raise forms.ValidationError(say("Choose first what to change."))
        return values

    def changes(self):
        """{name of the field in the form of a task: what to enter there}, and the days"""
        values, entries = self.cleaned_data, {}
        if status := values["set_status"]:
            entries["status"] = status.name
        if person := values["set_assignee"]:
            entries["assignee"] = "" if person == NOBODY else person
        if values["set_priority"]:
            entries["priority"] = values["set_priority"]
        if values["set_due"]:
            entries["due"] = as_text(values["set_due"])
        return entries, values["move_days"] or 0


class MoveForm(BaseForm):
    move_project = forms.ModelChoiceField(
        label=later("Move to the project"),
        queryset=None,
        to_field_name="key",
        empty_label=later("— choose —"),
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose the project to which the task moves.")
        ),
    )

    def __init__(self, data=None, *, projects):
        super().__init__(data)
        self.fields["move_project"].queryset = projects
        self.fields["move_project"].label_from_instance = lambda one: f"{one.key} – {one.name}"


class RepeatForm(BaseForm):
    """How a task comes back"""

    repeat_every = forms.IntegerField(
        label=later("Every"),
        required=False,
        min_value=1,
        max_value=999,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("Every: enter a whole number from 1 to 999."),
        ),
    )
    repeat_unit = forms.ChoiceField(
        label=later("What"),
        choices=Repeat.Unit,
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose days, weeks or another.")
        ),
    )
    weekdays = forms.MultipleChoiceField(
        label=later("On these weekdays"),
        choices=WEEKDAYS,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=later("Only for “weekdays”. With “every 2” it is every second week."),
        error_messages={"invalid_choice": later("Weekdays: tick some of the seven days.")},
    )
    repeat_way = forms.ChoiceField(
        label=later("When"),
        choices=Repeat.Way,
        help_text=later(
            "“By calendar”: each on its day. “After done”: so long after the last one was closed."
        ),
        error_messages=dict.fromkeys(
            ["required", "invalid_choice"], later("Choose “by calendar” or “after done”.")
        ),
    )
    repeat_from = day_field(later("From"), later("Enter the day from which it comes back."))
    repeat_until = day_field(later("Until"))
    repeat_times = forms.IntegerField(
        label=later("How often"),
        required=False,
        min_value=1,
        max_value=9999,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        help_text=later("With the first one. Empty: without an end."),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("How often: enter a whole number from 1 to 9999."),
        ),
    )
    repeat_version = version_field()

    def __init__(self, data=None, *, task):
        repeat = task.repeat
        initial = {
            "repeat_every": 1,
            "repeat_unit": Repeat.Unit.WEEKS,
            "repeat_way": Repeat.Way.CALENDAR,
            "repeat_from": task.start or task.due or timezone.localdate(),
        }
        if repeat:
            initial = {
                "repeat_every": repeat.every,
                "repeat_unit": repeat.unit,
                "weekdays": list(repeat.weekdays),
                "repeat_way": repeat.way,
                "repeat_from": repeat.begin,
                "repeat_until": repeat.until,
                "repeat_times": repeat.times,
                "repeat_version": repeat.version,
            }
        super().__init__(data, initial=initial)

    def clean(self):
        values = super().clean()
        unit, first, until = (values.get(f"repeat_{name}") for name in ("unit", "from", "until"))
        if unit == Repeat.Unit.WEEKDAYS and not values.get("weekdays"):
            self.add_error("weekdays", say("Tick at least one weekday."))
        in_numbers = (Repeat.Unit.DAYS, Repeat.Unit.WEEKS, Repeat.Unit.MONTHS)
        if unit in in_numbers and "repeat_every" not in self.errors and not values["repeat_every"]:
            self.add_error(
                "repeat_every", say("Enter after how many {unit} it comes back.", unit=unit)
            )
        if first and until and until < first:
            self.add_error("repeat_until", say("It can't end before the first day."))
        return values

    def values(self):
        """As in tasks.repeats.save_repeat"""
        values = self.cleaned_data
        on_weekdays = values["repeat_unit"] == Repeat.Unit.WEEKDAYS
        return {
            "every": values["repeat_every"] or 1,
            "unit": values["repeat_unit"],
            "weekdays": "".join(sorted(values["weekdays"])) if on_weekdays else "",
            "way": values["repeat_way"],
            "begin": values["repeat_from"],
            "until": values["repeat_until"],
            "times": values["repeat_times"],
        }


class SearchForm(BaseForm):
    search = forms.CharField(
        label=later("Word or number"),
        required=False,
        widget=forms.TextInput(attrs={"type": "search", "autofocus": True}),
    )
