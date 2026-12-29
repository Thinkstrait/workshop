"""What happens to a task, for those whom it concerns. tasks.services calls this."""

from collections import defaultdict

from workshop.says import say

from .mentions import mentioned
from .models import Reason
from .tell import Teller

# The changes of which people hear who watch a task
WATCHED = ("status", "start", "due", "assignee", "priority")


class TaskNews:
    """Made before a task is changed, because it matters who watched it then and what its
    description was. Afterwards call tell(), once for everything that was done."""

    def __init__(self, task, actor, teller=None):
        self.task, self.teller = task, teller or Teller(actor)
        self.watchers = list(task.watchers.values_list("user", flat=True))
        self.description = task.description

    def tell(self, changes=(), comment=None):
        """changes: [tasks.models.Change]. Returns the names of people who were mentioned but
        can't see the task."""
        relevant = [
            [change.field, change.old, change.new]
            for change in changes
            if change.field in WATCHED and not change.own_field_id
        ]
        reasons = defaultdict(set)
        if relevant or comment:
            for person in self.watchers:
                reasons[person].add(Reason.WATCHED)
        if any(field == "assignee" for field, _, _ in relevant) and self.task.assignee_id:
            reasons[self.task.assignee_id].add(Reason.GIVEN)
        found = mentioned(self.task.description, self.description)
        lines = [say("The mention is in the description.")] if found else []
        found += mentioned(comment.text) if comment else []
        return self._send(
            reasons, found, lines=lines, comment=comment, changes=relevant, is_change=bool(changes)
        )

    def _send(self, reasons, found, comment=None, **more):
        not_told = []
        for people in found:
            seeing = [one for one in people if self.teller.sees(one.pk, self.task.project)]
            for person in seeing:
                reasons[person.pk].add(Reason.MENTIONED)
            if not seeing:
                not_told.append(people[0].name)
        self.teller.tell(
            reasons,
            project=self.task.project,
            task=self.task,
            comments=[comment.pk] if comment else [],
            **more,
        )
        return list(dict.fromkeys(not_told))


def tell_new_task(task, actor, teller=None):
    """Returns names like TaskNews.tell"""
    reasons = defaultdict(set)
    if task.assignee_id:
        reasons[task.assignee_id].add(Reason.GIVEN)
    found = mentioned(task.description)
    lines = [say("This is a new task.")]
    return TaskNews(task, actor, teller)._send(reasons, found, lines=lines, is_change=True)


def tell_corrected(comment, actor, before):
    """Only people who weren't mentioned in the comment before hear of it."""
    found = mentioned(comment.text, before)
    if not found:
        return []
    return TaskNews(comment.task, actor)._send(defaultdict(set), found, comment=comment)


def tell_moved(actor, changes):
    """For many tasks that got other days, because something they hang on has changed"""
    from tasks.models import Task

    by_task = defaultdict(list)
    for change in changes:
        if change.field in WATCHED:
            by_task[change.task_id].append(change)
    if not by_task:
        return
    teller = Teller(actor)
    tasks = Task.objects.filter(pk__in=by_task).select_related("project")
    for task in tasks.prefetch_related("watchers"):
        reasons = {watcher.user_id: {Reason.WATCHED} for watcher in task.watchers.all()}
        changed = [[change.field, change.old, change.new] for change in by_task[task.pk]]
        teller.tell(reasons, project=task.project, task=task, changes=changed, is_change=True)
