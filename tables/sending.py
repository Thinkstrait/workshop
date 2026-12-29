"""Saved tables that come into the inbox by themselves. On its day a table is worked out for each
person, with what that person sees, and kept in the message as it was then."""

import logging
import threading
import time

from django.db import connection, transaction
from django.utils import timezone

from inbox.models import Reason
from inbox.tell import Teller
from projects.access import visible_projects
from workshop.says import say

from .models import SavedTable
from .table import Table

PAUSE = 60  # seconds

log = logging.getLogger("django.tables")


def due_on(day):
    tables = SavedTable.objects.exclude(send_on=[]).filter(owner__is_active=True)
    found = tables.select_related("project").prefetch_related("send_to")
    return [
        table
        for table in found
        if table.is_due(day) and not (table.project and table.project.archived)
    ]


def why_not(person, saved):
    """A sentence if somebody can't get this table, otherwise nothing"""
    if saved.project and not visible_projects(person).filter(pk=saved.project_id).exists():
        return say("{name} can't see the project {key}.", name=person.name, key=saved.project.key)
    if not Table(person, saved.entries, saved.project).found:
        return say("{name} can't see a field that is in this table.", name=person.name)
    return ""


def send_tables(teller, once):
    """once: remembers what was told for the day, see inbox.daily. Returns how many were sent."""
    count = 0
    for saved in due_on(teller.day):
        for person in saved.send_to.all():
            if not person.is_active or once.was_told(person.pk, Reason.REPORT, saved.pk):
                continue
            if why_not(person, saved):
                continue
            table = Table(person, saved.entries, saved.project)
            count += once.tell(
                teller, person.pk, Reason.REPORT, saved.pk,
                project=saved.project,
                figures={"name": saved.name, "address": table.link()} | table.figures(),
                figures_of=table.projects,
            )  # fmt: skip
    return count


# A table is wanted with the figures of its day, also when that is a Sunday on which nobody opens a
# page. So for this the server doesn't wait for somebody, as it does with the other daily work.


def send_todays():
    from inbox.daily import Once  # it uses this

    day = timezone.localdate()
    if due_on(day):
        with transaction.atomic():  # another process does the same; the second one finds it done
            send_tables(Teller(day=day), Once(day))


def _watch():
    done = None
    while True:
        today = timezone.localdate()
        if today != done:
            try:
                send_todays()
                done = today
            except Exception:
                log.exception(say("Sending the saved tables has failed."))
            finally:
                connection.close()
        time.sleep(PAUSE)


def start_watching():
    threading.Thread(target=_watch, name="saved-tables", daemon=True).start()
