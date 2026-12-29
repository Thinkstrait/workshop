"""What the page of a task shows about clients: the report it comes from with its clocks, who reads
what goes out, whether it is accepted, and the approvals"""

from django.utils import timezone

from answers.clock import clocks_of
from approvals.forms import AskForm
from approvals.services import rows_for
from workshop.says import say

from .access import simple_status
from .models import Access, Door


class OnTask:
    def __init__(self, task, user, rights, ask_form=None):
        self.task, self.rights = task, rights
        self.report = getattr(task, "client_report", None)
        self.approvals = rows_for(task, user)
        self.can_ask = rights.work and not task.project.is_template
        self.ask_form = ask_form or (AskForm(project=task.project) if self.can_ask else None)
        accepted = task.acceptances.filter(current=True).select_related("user").first()
        self.accepted = accepted if accepted and accepted.accepted else None
        self.waits_since = accepted.since if accepted and not accepted.accepted else None
        self.answer = self.solution = None
        if self.report:
            self.report.task = task
            self.answer, self.solution = clocks_of(self.report, timezone.now())

    @property
    def standing_still(self):
        return bool(self.solution and self.task.status.waiting)

    def _marked(self, name):
        clocks = ((say("first answer"), self.answer), ("solution", self.solution))
        return ", ".join(text for text, clock in clocks if clock and getattr(clock, name))

    @property
    def hurry(self):
        return self._marked("hurry")

    @property
    def too_late(self):
        return self._marked("too_late")

    @property
    def readers(self):
        """Who reads a comment that goes out, now"""
        if self.report:
            guest = (
                "" if self.report.user.is_client else say(", with the secret link of the report")
            )
            return f"{self.report.user.name}{guest}"
        if not (self.task.for_clients and Door.of(self.task.project).show_tasks):
            return ""
        here = Access.objects.filter(project=self.task.project, since__isnull=False)
        return ", ".join(here.values_list("user__name", flat=True))

    @property
    def simple_status(self):
        return simple_status(self.task.status)
