"""How things look in the answers, and in what hooks sends to other systems"""

from collections import defaultdict
from decimal import Decimal

from custom.models import Kind, all_fields, read_raw
from hours.amounts import show
from tasks.models import Value


def number(value):
    """None, or a number as short as possible: 8 instead of 8.0"""
    if value is None or value == "":
        return None
    value = Decimal(value)
    return int(value) if value == value.to_integral_value() else float(value)


def day(value):
    return value and value.isoformat()


def moment(value):
    return value and value.isoformat(timespec="seconds")


def email(person):
    return person.shown_email if person else None


def own_value(own, raw):
    if own.kind == Kind.YES_NO:
        return raw == "yes"
    if own.is_number:
        return number(raw)
    return own.show(raw) or None


def tasks(found, sees_all):
    """found: tasks with their project, type, status and assignee; sees_all(project): whether the
    receiver sees there also what is only for managers"""
    raws = defaultdict(dict)
    for one, own, raw in Value.objects.filter(task__in=found).values_list("task", "field", "raw"):
        raws[one][own] = raw
    fields, sees = all_fields(), {}
    for one in found:
        if one.project_id not in sees:
            sees[one.project_id] = sees_all(one.project)
    return [_task(one, fields, raws[one.pk], sees[one.project_id]) for one in found]


def _task(one, fields, raws, manage):
    where = one.type_id, one.project_id
    return {
        "number": one.pk,
        "version": one.version,
        "project": one.project.key,
        "title": one.title,
        "description": one.description,
        "type": one.type.name,
        "status": one.status.name,
        "priority": one.priority,
        "assignee": email(one.assignee),
        "start": day(one.start),
        "due": day(one.due),
        "estimate": number(one.estimate),
        "percent": one.percent,
        "parent": one.parent_id,
        "fields": {
            own.name: own_value(own, read_raw(own, raws, *where))
            for own in fields
            if own.seen_by(manage) and own.applies(*where)
        },
        "reference": one.reference or None,
    }


def comment(one):
    return {
        "id": one.pk,
        "task": one.task_id,
        "author": one.author.name,
        "email": email(one.author),
        "at": moment(one.created_at),
        "text": one.text,
        "for_client": one.for_client,
    }


def entry(one):
    return {
        "id": one.pk,
        "task": one.task_id,
        "person": email(one.user),
        "day": day(one.day),
        "time": show(one.minutes),
        "hours": number(Decimal(one.minutes) / 60),
        "kind": one.kind.name,
        "note": one.note,
    }


def file(one):
    return {
        "id": one.pk,
        "task": one.task_id,
        "name": one.name,
        "size": one.size,
        "at": moment(one.added_at),
    }


def project(one):
    return {
        "key": one.key,
        "name": one.name,
        "description": one.description,
        "parent": one.parent.key if one.parent else None,
    }


def person(one):
    return {"email": one.email, "name": one.name}


def milestone(one, sees_all):
    """The amount is only for managers, so for others it isn't even there."""
    shown = {
        "id": one.pk,
        "project": one.project.key,
        "name": one.name,
        "day": day(one.day),
        "description": one.description,
        "closed": one.closed,
        "closed_at": moment(one.closed_at),
    }
    return shown | ({"amount": number(one.amount)} if sees_all else {})


def invoice(one):
    """Amounts in euros. A cancellation has negative ones, and says what it cancels."""
    return {
        "number": one.number,
        "project": one.project.key,
        "date": day(one.date),
        "first": day(one.first),
        "last": day(one.last),
        "client_address": one.client_address,
        "lines": [{"text": line.text, "amount": cents(line.cents)} for line in one.lines.all()],
        "net": cents(one.net_cents),
        "tax_percent": number(one.tax),
        "tax": cents(one.tax_cents),
        "total": cents(one.total_cents),
        "cancels": one.cancels.number if one.cancels else None,
        "issued_by": email(one.issued_by),
    }


def cents(value):
    return number(Decimal(value) / 100)
