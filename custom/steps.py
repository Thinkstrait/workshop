"""The rules of the steps from one status to another, and of the fields that are fixed.

As long as a type has no steps, everything is allowed. A manager can do what a worker can. The
administrator can take every step and only has to respect that it needs a different person."""

from projects.models import Role

from .models import Fixed, Status, Step

# The fields that every task has, by the names that the administrator's forms use
NEEDED_FIELDS = ["assignee", "due", "estimate"]
BUILTIN_FIELDS = [
    "title", "description", "assignee", "start", "due", "estimate", "priority"
]  # fmt: skip


def steps_of(type_id):
    return list(
        Step.objects.filter(type=type_id).select_related(
            "old", "new", "own__first", "own__second", "give_person"
        )
    )


def listed(steps, old, new, rights):
    """The steps between two statuses that the person can use. If there are two, the one for
    managers comes first; it's enough to fulfil what one of them demands."""
    found = [
        step
        for step in steps
        if (step.old_id, step.new_id) == (old.pk, new.pk)
        and (rights.manage or step.role == Role.WORKER)
    ]
    return sorted(found, key=lambda step: step.role != Role.MANAGER)


def possible(type_id, old, rights):
    """[(status, the listed steps to it)] for the present status and all that can be chosen."""
    steps = steps_of(type_id)
    found = [(new, listed(steps, old, new, rights)) for new in Status.objects.all()]
    return [
        (new, ways) for new, ways in found if new == old or ways or not steps or rights.is_admin
    ]


def who(steps, old, new):
    """The role that is needed at least, or nothing if nobody can take the step."""
    if old == new:
        return ""
    if not steps:
        return Role.WORKER.value
    roles = {step.role for step in steps if (step.old_id, step.new_id) == (old.pk, new.pk)}
    return next((role.value for role in (Role.WORKER, Role.MANAGER) if role in roles), "")


def fixed_fields(type_id, status_id):
    """The keys of the fields that nobody can change now. A result is fixed by fixing the two
    numbers it is calculated from."""
    keys = set()
    rows = Fixed.objects.filter(type=type_id, status=status_id)
    for row in rows.select_related("own__first", "own__second"):
        if row.own and row.own.calculated:
            keys |= {row.own.first.key, row.own.second.key}
        else:
            keys.add(row.own.key if row.own else row.builtin)
    return keys
