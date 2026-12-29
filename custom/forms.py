from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from people.models import User, choice_labels
from projects.models import Project
from workshop.forms import BaseForm, LongTextField, text_field
from workshop.says import later, listed, say, word

from .models import (
    LONGEST_TEXT,
    Entry,
    Field,
    Fixed,
    Kind,
    Operation,
    Status,
    Step,
    TaskType,
    find,
    read_number,
)
from .steps import BUILTIN_FIELDS, NEEDED_FIELDS


def _is_taken(name, others):
    return any(name.casefold() == other.casefold() for other in others)


class NamedField(forms.Field):
    """To choose a type or a status by its name, see custom.models.Named."""

    widget = forms.Select

    def offer(self, things, understood=None, empty=None):
        """understood: if somebody sends one of these instead, that isn't a mistake here."""
        self.things = things
        self.understood = things if understood is None else understood
        self.widget.choices = [("", empty)] if empty else []
        self.widget.choices += [(thing.name, thing.shown) for thing in things]

    def clean(self, name):
        if not name:
            if self.required:
                raise ValidationError(say("{label}: choose one.", label=self.label))
            return None
        thing = find(self.understood, name)
        if thing is None:
            raise ValidationError(say("{label}: choose one from the list.", label=self.label))
        return thing

    def bound_data(self, data, initial):
        if not data and not self.required:
            return data
        thing = find(self.things, data or "")
        return thing.name if thing else initial


def german_name_field():
    return text_field(
        later("German name"),
        max_length=100,
        help_text=later(
            "For whoever reads the pages in German. If it is empty, they see the other name."
        ),
    )


def _refuse_taken_german(form, others):
    """Two things must not look the same: a German name can't be the name of another one either."""
    for name in ("name", "german_name"):
        typed = form.cleaned_data.get(name)
        if not typed:
            continue
        for other in others:
            both = [other.german_name] if name == "name" else [other.name, other.german_name]
            if _is_taken(typed, filter(None, both)):
                form.add_error(
                    name,
                    say("“{typed}” is used for “{other}” already.", typed=typed, other=other.name),
                )
                break


def _next_position(model):
    last = model.objects.last()
    return last.position + 1 if last else 0


class TypeForm(BaseForm):
    name = text_field(later("Name"), later("A type needs a name."), max_length=100)
    german_name = german_name_field()
    text = LongTextField(
        label=later("Text from the start"),
        required=False,
        strip=False,
        rows=5,
        help_text=later("Stands in the description when somebody makes a task of this type."),
    )

    def __init__(self, *args, type=None, **kwargs):
        names = ("name", "german_name", "text")
        initial = {name: getattr(type, name) for name in names} if type else {}
        super().__init__(*args, initial=initial, **kwargs)
        self.type = type

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = TaskType.objects.exclude(pk=self.type and self.type.pk)
        if _is_taken(name, others.values_list("name", flat=True)):
            raise ValidationError(say("There is already a type “{name}”.", name=name))
        return name

    def clean_text(self):
        text = self.cleaned_data["text"]
        return text if text.strip() else ""

    def clean(self):
        _refuse_taken_german(self, TaskType.objects.exclude(pk=self.type and self.type.pk))
        return super().clean()

    def save(self):
        kind = self.type
        if kind is None:
            kind = TaskType(name=self.cleaned_data["name"], position=_next_position(TaskType))
        kind.rename(self.cleaned_data["name"])
        kind.german_name = self.cleaned_data["german_name"]
        kind.text = self.cleaned_data["text"]
        kind.save()
        return kind


class FieldForm(BaseForm):
    """For a new field, or to change one. What doesn't belong to the kind is ignored."""

    name = text_field(later("Name"), later("A field needs a name."), max_length=100)
    german_name = german_name_field()
    kind = forms.ChoiceField(
        label=later("Kind"),
        choices=Kind,
        initial=Kind.TEXT,
        error_messages=dict.fromkeys(["required", "invalid_choice"], later("Kind: choose one.")),
    )
    entries = LongTextField(
        label=later("Entries"), required=False, rows=5, help_text=later("One per line.")
    )
    first = forms.CharField(label=later("First number field"), required=False)
    operation = forms.ChoiceField(
        label=later("Operation"),
        choices=Operation,
        required=False,
        error_messages={"invalid_choice": later("Operation: choose one.")},
    )
    second = forms.CharField(label=later("Second number field"), required=False)
    smallest = forms.CharField(label=later("Smallest value"), required=False)
    largest = forms.CharField(label=later("Largest value"), required=False)
    longest = forms.IntegerField(
        label=later("Greatest length"),
        required=False,
        min_value=1,
        max_value=LONGEST_TEXT,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        help_text=later("In characters."),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later(
                "Greatest length: enter a whole number from 1 to {LONGEST_TEXT}.",
                LONGEST_TEXT=LONGEST_TEXT,
            ),
        ),
    )
    from_start = forms.CharField(label=later("Value from the start"), required=False)
    for_types = forms.ModelMultipleChoiceField(
        label=later("For these types"),
        queryset=TaskType.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=later("None ticked means all."),
        error_messages=dict.fromkeys(
            ["list", "invalid_choice", "invalid_pk_value"], later("Types: choose from the list.")
        ),
    )
    for_projects = forms.CharField(
        label=later("For these projects"),
        required=False,
        help_text=later("Their keys with commas, like HALL, ROOF. Empty means all."),
    )
    required = forms.BooleanField(
        label=later("Has to be filled in"),
        required=False,
        help_text=later(
            "Counts when somebody saves a task. Yes/no always is: not ticked means no."
        ),
    )
    in_list = forms.BooleanField(label=later("Column in the list of tasks"), required=False)
    managers_only = forms.BooleanField(
        label=later("Only for managers"),
        required=False,
        help_text=later("Workers and readers don't see it anywhere."),
    )

    # Which input belongs to which kinds; the others are for all. app.js hides what doesn't fit.
    KINDS = {
        "entries": [Kind.CHOICE],
        "first": [Kind.CALCULATED],
        "operation": [Kind.CALCULATED],
        "second": [Kind.CALCULATED],
        "smallest": [Kind.NUMBER],
        "largest": [Kind.NUMBER],
        "longest": [Kind.TEXT],
        "from_start": [kind for kind in Kind if kind != Kind.CALCULATED],
        "required": [kind for kind in Kind if kind != Kind.CALCULATED],
    }

    NOTHING = {"first": None, "second": None, "longest": None, "required": False}

    def __init__(self, *args, field=None, **kwargs):
        initial = {}
        if field:
            initial = {
                name: getattr(field, name)
                for name in (
                    "name german_name kind smallest largest longest operation required in_list managers_only"
                ).split()
            }
            initial |= {
                "from_start": field.start_text,
                "first": field.first and field.first.name,
                "second": field.second and field.second.name,
                "for_types": [t.pk for t in field.types.all()],
                "for_projects": ", ".join(p.key for p in field.projects.all()),
            }
        super().__init__(*args, initial=initial, **kwargs)
        self.field = field
        if field and field.kind == Kind.CHOICE:
            self.fields["entries"].label = say("More entries")
            self.fields["entries"].help_text = say("One per line. Those that it has are below.")
        for name in ("first", "second"):
            self.fields[name].widget.attrs.update(list="number-fields", autocomplete="off")
        for name in ("smallest", "largest"):
            self.fields[name].widget.attrs.update(inputmode="decimal", autocomplete="off")

    def number_fields(self):
        return Field.objects.filter(kind=Kind.NUMBER)

    def parts(self):
        """The inputs in their order, each with the kinds that it belongs to."""
        for bound in self:
            yield bound, " ".join(self.KINDS.get(bound.name, []))

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = Field.objects.exclude(pk=self.field and self.field.pk)
        if _is_taken(name, others.values_list("name", flat=True)):
            raise ValidationError(say("There is already a field “{name}”.", name=name))
        return name

    def clean_kind(self):
        kind, field = self.cleaned_data["kind"], self.field
        if field and kind != field.kind:
            if field.values.exclude(raw="").exists():
                raise ValidationError(
                    say(
                        "Kind: it stays “{kind}”, because there are tasks with a value.",
                        kind=word(field.kind),
                    )
                )
            using = Field.objects.filter(first=field) | Field.objects.filter(second=field)
            if user := using.first():
                raise ValidationError(
                    say(
                        "Kind: it stays “{kind}”, because “{user}” is calculated from it.",
                        kind=word(field.kind),
                        user=user,
                    )
                )
        return kind

    def clean_for_projects(self):
        keys = [key.strip().upper() for key in self.cleaned_data["for_projects"].split(",")]
        projects = {p.key: p for p in Project.objects.filter(key__in=keys)}
        missing = [key for key in dict.fromkeys(keys) if key and key not in projects]
        if missing:
            raise ValidationError(
                say("There is no project with the key {missing}.", missing=listed(missing))
            )
        return list(projects.values())

    def clean_entries(self):
        """The names of the entries to be added."""
        names = [line.strip() for line in self.cleaned_data["entries"].split("\n")]
        names = [name for name in names if name]
        for i, name in enumerate(names):
            if len(name) > 100:
                raise ValidationError(
                    say("Entries: at most 100 characters, please: “{name}…”.", name=name[:30])
                )
            if _is_taken(name, names[:i]):
                raise ValidationError(say("Entries: “{name}” is there twice.", name=name))
        return names

    def clean(self):
        values = super().clean()
        _refuse_taken_german(self, Field.objects.exclude(pk=self.field and self.field.pk))
        kind = values.get("kind")
        for name, kinds in self.KINDS.items():
            if kind and kind not in kinds:
                self.errors.pop(name, None)
                values[name] = self.NOTHING.get(name, "")
        if kind == Kind.NUMBER:
            self._clean_limits(values)
        elif kind == Kind.CALCULATED:
            self._clean_calculation(values)
        elif kind == Kind.CHOICE and "entries" in values:
            self._entries = self._with_new(values["entries"])
            if not any(entry.active for entry in self._entries):
                self.add_error("entries", say("Entries: a choice needs at least one."))
        if kind and values.get("from_start") and not self.errors:
            self._clean_from_start(kind, values)
        return values

    def _clean_limits(self, values):
        for name in ("smallest", "largest"):
            if text := values.get(name):
                values[name] = read_number(text)
                if values[name] is None:
                    self.add_error(
                        name, say("{label}: enter a number.", label=self.fields[name].label)
                    )
        if values.get("smallest") and values.get("largest"):
            if Decimal(values["smallest"]) > Decimal(values["largest"]):
                self.add_error("largest", say("The largest value can't be less than the smallest."))

    def _clean_calculation(self, values):
        numbers = {field.name.casefold(): field for field in self.number_fields()}
        for name in ("first", "second"):
            typed = values.get(name, "")
            values[name] = numbers.get(typed.casefold())
            if values[name] is None or values[name] == self.field:
                self.add_error(
                    name,
                    say(
                        "{label}: there is no number field “{typed}”.",
                        label=self.fields[name].label,
                        typed=typed,
                    )
                    if typed
                    else say(
                        "{label}: enter the name of a number field.", label=self.fields[name].label
                    ),
                )
        if not values.get("operation") and "operation" not in self.errors:
            self.add_error("operation", say("Operation: choose one."))

    def _with_new(self, names):
        """All entries together with the new ones. One that was taken out comes back."""
        old = list(self.field.entries.all()) if self.field else []
        for name in names:
            same = [entry for entry in old if entry.name.casefold() == name.casefold()]
            if same:
                same[0].active = True
            else:
                old.append(Entry(name=name))
        return old

    def _clean_from_start(self, kind, values):
        text = values["from_start"]
        try:
            if kind == Kind.CHOICE:  # new entries have no number yet, see save
                if not find([e for e in self._entries if e.active], text):
                    raise ValidationError(say("there is no entry “{text}”.", text=text))
            else:
                settings = {
                    n: values[n] for n in ("name", "kind", "smallest", "largest", "longest")
                }
                values["from_start"] = Field(**settings).read(text)
        except ValidationError as error:
            self.add_error(
                "from_start", say("Value from the start: {messages}", messages=error.messages[0])
            )

    def save(self):
        values, field = self.cleaned_data, self.field or Field()
        for name in (
            "name german_name kind smallest largest longest first operation second required in_list "
            "managers_only from_start"
        ).split():
            setattr(field, name, values[name])
        field.save()
        field.types.set(values["for_types"])
        field.projects.set(values["for_projects"])
        if field.kind == Kind.CHOICE:
            for entry in self._entries:
                entry.field = field
                entry.save()
            if field.from_start:
                active = [entry for entry in self._entries if entry.active]
                field.from_start = find(active, field.from_start).raw
                field.save()
        else:
            field.entries.all().delete()
        return field


class EntryForm(BaseForm):
    entry_name = text_field(later("Name"), later("An entry needs a name."), max_length=100)

    def __init__(self, *args, entry, **kwargs):
        super().__init__(*args, initial={"entry_name": entry.name}, auto_id=False, **kwargs)
        self.fields["entry_name"].widget.attrs["aria-label"] = say("Name of the entry")
        self.entry = entry

    def clean_entry_name(self):
        name = self.cleaned_data["entry_name"]
        others = self.entry.field.entries.exclude(pk=self.entry.pk)
        for other in others:
            if _is_taken(name, [other.name]):
                raise ValidationError(
                    say("There is already an entry “{name}”.", name=name)
                    if other.active
                    else say(
                        "“{name}” was taken out, but tasks can still have it. Use another name, or add it again under “More entries”.",
                        name=name,
                    )
                )
        return name


class FromStartForm(BaseForm):
    """The statuses from the start stay as they are, only their German name can be entered."""

    german_name = german_name_field()

    def __init__(self, data=None, *, status):
        super().__init__(data, initial={"german_name": status.german_name})
        self.status = status

    def clean(self):
        _refuse_taken_german(self, Status.objects.exclude(pk=self.status.pk))
        return super().clean()

    def save(self):
        self.status.german_name = self.cleaned_data["german_name"]
        self.status.save(update_fields=["german_name"])
        return self.status


class StatusForm(BaseForm):
    name = text_field(later("Name"), later("A status needs a name."), max_length=100)
    german_name = german_name_field()
    closed = forms.BooleanField(
        label=later("Counts as closed"),
        required=False,
        help_text=later(
            "Otherwise it counts as open: in the lists, in “My tasks” and for all tasks that wait for this one."
        ),
    )

    waiting = forms.BooleanField(
        label=later("Waiting"),
        required=False,
        help_text=later(
            "As long as a report of a client has this status, the clock for its solution stands still."
        ),
    )

    # Stand for several statuses in the filter above the list of tasks
    RESERVED = ["open", "all"]

    def __init__(self, *args, status=None, **kwargs):
        names = ("name", "german_name", "closed", "waiting")
        initial = {name: getattr(status, name) for name in names} if status else {}
        super().__init__(*args, initial=initial, **kwargs)
        self.status = status

    def clean_name(self):
        name = self.cleaned_data["name"]
        others = Status.objects.exclude(pk=self.status and self.status.pk)
        if _is_taken(name, others.values_list("name", flat=True)):
            raise ValidationError(say("There is already a status “{name}”.", name=name))
        if _is_taken(name, self.RESERVED):
            raise ValidationError(
                say("“{name}” has another meaning in the filter. Use another name.", name=name)
            )
        return name

    def clean_german_name(self):
        name = self.cleaned_data["german_name"]
        if _is_taken(name, [*self.RESERVED, "offen", "alle"]):
            raise ValidationError(
                say("“{name}” has another meaning in the filter. Use another name.", name=name)
            )
        return name

    def clean(self):
        _refuse_taken_german(self, Status.objects.exclude(pk=self.status and self.status.pk))
        return super().clean()

    def clean_closed(self):
        from tasks.models import Task  # which needs this package itself

        closed = self.cleaned_data["closed"]
        if self.status and self.status.closed and not closed:
            if Task.objects.filter(status=self.status, milestone__closed_at__isnull=False).exists():
                raise ValidationError(
                    say(
                        "“{status}” has to count as closed, because tasks of closed milestones have this status.",
                        status=self.status,
                    )
                )
        return closed

    def save(self):
        name = self.cleaned_data["name"]
        status = self.status or Status(name=name, position=_next_position(Status))
        status.rename(name)
        status.german_name = self.cleaned_data["german_name"]
        status.closed, status.waiting = self.cleaned_data["closed"], self.cleaned_data["waiting"]
        status.save()
        return status


class StepsForm(BaseForm):
    """What the three forms on the page "steps" have in common."""

    def offer_fields(self, name, builtin, empty=None):
        """The fields of a task by their names; kept as {what is sent: values of SomeField}."""
        found = {key: {"builtin": key, "own": None} for key in builtin}
        labels = dict(zip(builtin, builtin, strict=True))
        for own in Field.objects.all():
            key = own.key if own.name in found else own.name
            found[key] = {"builtin": "", "own": own}
            labels[key] = own.name if key == own.name else say("{name} (own field)", name=own.name)
        self.choosable = found
        self.fields[name].choices = [*([("", empty)] if empty else []), *labels.items()]

    def clean_field(self, name, kind):
        """The chosen field as SomeField keeps it. The type has to have it."""
        chosen = self.choosable.get(self.cleaned_data.get(name), {"builtin": "", "own": None})
        if chosen["own"] and kind and not chosen["own"].in_type(kind.pk):
            self.add_error(
                name,
                say(
                    "A task of the type “{kind}” doesn't have the field “{own}”.",
                    kind=kind,
                    own=chosen["own"],
                ),
            )
        return chosen


def _field_choice(label, **kwargs):
    return forms.ChoiceField(
        label=label,
        error_messages={
            "required": later("{label}: choose one.", label=label),
            "invalid_choice": later("{label}: choose one from the list.", label=label),
        },
        **kwargs,
    )


class StepForm(StepsForm):
    type = NamedField(label=later("Type"))
    old = NamedField(label=later("From"), widget=forms.Select(attrs={"data-testid": "from"}))
    new = NamedField(label=later("To"), widget=forms.Select(attrs={"data-testid": "to"}))
    role = _field_choice(
        later("Who may do it"),
        choices=Step._meta.get_field("role").choices,
        help_text=later("A manager can do everything that a worker can."),
    )
    need_comment = forms.BooleanField(label=later("Needs a comment"), required=False)
    other_person = forms.BooleanField(
        label=later("Needs a different person"),
        required=False,
        help_text=later(
            "Whoever set the task to its present status can't do it, not even the administrator."
        ),
    )
    need_field = _field_choice(
        later("Has to be filled in"),
        required=False,
        help_text=later("A yes/no has to be ticked."),
    )
    give_to = _field_choice(later("Gives the task to"), required=False)
    set_percent = forms.IntegerField(
        label=later("Sets the percentage to"),
        required=False,
        min_value=0,
        max_value=100,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
        help_text=later("Empty: changes nothing."),
        error_messages=dict.fromkeys(
            ["invalid", "min_value", "max_value"],
            later("The percentage must be a whole number from 0 to 100."),
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["type"].offer(list(TaskType.objects.all()))
        for name in ("old", "new"):
            self.fields[name].offer(list(Status.objects.all()))
        self.offer_fields("need_field", NEEDED_FIELDS, empty=say("— nothing —"))
        self.people = {str(person.pk): person for person in User.objects.staff()}
        labels = choice_labels(self.people.values())
        self.fields["give_to"].choices = [
            ("", say("— changes nothing —")),
            *((give.value, give.label) for give in (Step.Give.MAKER, Step.Give.NOBODY)),
            *((str(pk), label) for pk, label in labels.items()),
        ]

    def clean(self):
        values = super().clean()
        self.need = self.clean_field("need_field", values.get("type"))
        old, new = values.get("old"), values.get("new")
        if old and old == new:
            self.add_error("new", say("“From” and “to” must be two different statuses."))
        if new and new.pk == Status.DONE and values.get("set_percent") not in (None, 100):
            self.add_error("set_percent", say("A task that is done always has 100 percent."))
        if not self.errors:
            same = {name: values[name] for name in ("type", "old", "new", "role")}
            if Step.objects.filter(**same).exists():
                self.add_error(
                    None, say("This step is there already. To change it, remove it first.")
                )
        return values

    def save(self):
        values = self.cleaned_data
        give = values["give_to"]
        person = self.people.get(give)
        return Step.objects.create(
            **{
                name: values[name]
                for name in ("type", "old", "new", "role", "need_comment", "other_person")
            },
            **self.need,
            give=Step.Give.PERSON if person else give,
            give_person=person,
            percent=values["set_percent"],
        )


class FixedForm(StepsForm):
    fixed_type = NamedField(label=later("Type"))
    fixed_status = NamedField(label=later("Status"))
    fixed_field = _field_choice(later("Field that can't be changed"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fixed_type"].offer(list(TaskType.objects.all()))
        self.fields["fixed_status"].offer(list(Status.objects.all()))
        self.offer_fields("fixed_field", BUILTIN_FIELDS)

    def clean(self):
        values = super().clean()
        self.chosen = self.clean_field("fixed_field", values.get("fixed_type"))
        return values

    def save(self):
        fixed, _ = Fixed.objects.get_or_create(
            type=self.cleaned_data["fixed_type"],
            status=self.cleaned_data["fixed_status"],
            **self.chosen,
        )
        return fixed


class ParentForm(StepsForm):
    parent_type = NamedField(label=later("Type of the parent task"))
    parent_status = NamedField(label=later("Goes to"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent_type"].offer(list(TaskType.objects.all()))
        self.fields["parent_status"].offer(
            list(Status.objects.all()), empty=say("— stays as it is —")
        )

    def save(self):
        kind = self.cleaned_data["parent_type"]
        kind.after_subtasks = self.cleaned_data["parent_status"]
        kind.save()
        return kind
