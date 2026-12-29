"""Makes and changes the tasks of a file. The rules are those of the pages: what is about one task is
checked by the same functions, and how all of them hang together is worked out once for all lines.
Otherwise a file with thousands of lines would take hours.

What would happen is found out by doing it and undoing it again, so it can't be anything else than
what happens afterwards. Lines with errors are found in several rounds: each one leaves out what was
refused in those before, until the rest fits together."""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db import transaction

from custom.models import Status, TaskType
from custom.steps import steps_of
from inbox.mentions import mentioned
from inbox.models import Reason
from inbox.on_tasks import TaskNews
from inbox.tell import Teller
from tasks.models import Task, Value, Watcher
from tasks.services import (
    Refused,
    _done_above,
    _in_the_way,
    _milestone_refusals,
    _new_parents,
    _on_working_days,
    _settle,
    _tasks_above,
    _too_early,
    _write,
    change_alone,
    make_tasks,
    refusals_among_others,
)
from workshop.says import listed, say

from .checking import Row
from .snapshot import Snapshot

MOST_ROUNDS = 30
MANY = 5


class _Undo(Exception):
    pass


@dataclass
class Result:
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    errors: list = field(default_factory=list)  # [(line, its reasons)]
    not_taken: list = field(default_factory=list)  # lines with values that are calculated
    moved: int = 0  # other tasks that follow
    before: dict = field(default_factory=dict)  # see imports.snapshot

    @property
    def fingerprint(self):
        """Whether it is still the same as what somebody has seen"""
        return [self.new, self.changed, [list(error) for error in self.errors]]


class Applying:
    def __init__(self, user, checking, name):
        """name: of the file, for the messages to people"""
        self.user, self.checking, self.name = user, checking, name
        self.project = checking.project
        self.rows = checking.rows

    def try_out(self):
        """What would happen"""
        try:
            with transaction.atomic():
                result = self._apply()
                raise _Undo
        except _Undo:
            return result

    def really(self, wanted):
        """Call it inside a transaction. wanted(result): whether it is what the person wants;
        otherwise nothing is done. Returns the result and whether it was done."""
        try:
            with transaction.atomic():
                result = self._apply()
                if not wanted(result):
                    raise _Undo
        except _Undo:
            return result, False
        return result, True

    def _apply(self):
        for _ in range(MOST_ROUNDS):
            self._leave_out_children()
            try:
                with transaction.atomic():
                    if not self._round([row for row in self.rows if not row.errors]):
                        raise _Undo
                    return self._result()
            except _Undo:
                continue
        raise Refused((None, say("The lines of this file depend on each other in too many ways.")))

    def _leave_out_children(self):
        """A new task can't come under one that isn't made."""
        found = True
        while found:
            found = False
            for row in self.rows:
                above = row.parent
                if not row.errors and isinstance(above, Row) and above.is_new and above.errors:
                    row.refuse(say("Parent task: line {line} has an error.", line=above.line))
                    found = True

    def _result(self):
        good = [row for row in self.rows if not row.errors]
        existing = [row for row in good if not row.is_new]
        changed = sum(bool(row.one and row.one.changes) for row in existing)
        numbers = {row.done.pk for row in good}
        return Result(
            new=len(good) - len(existing),
            changed=changed,
            unchanged=len(existing) - changed,
            errors=[(row.line, " ".join(row.errors)) for row in self.rows if row.errors],
            not_taken=[row.line for row in good if row.not_taken],
            moved=len(self.net.moved - numbers),
            before=self.snapshot.compare({row.done.pk for row in good if row.is_new}),
        )

    # One round

    def _round(self, rows):
        """Returns whether nothing was refused."""
        existing = [row for row in rows if not row.is_new]
        new = [row for row in rows if row.is_new]
        self.snapshot = Snapshot([row.task.pk for row in existing])
        self.teller = Teller(self.user)
        self._read_again(existing)
        self._make(new)
        if any(row.errors for row in rows):
            return False
        waiting = [row for row in existing if row.values]
        waiting += [row for row in new if row.status and row.done.status_id != row.status.pk]
        self._change(waiting)
        self._close_above(new)
        if any(row.errors for row in rows):
            return False
        try:
            self.net = _settle(self.user)
        except Refused as refusal:
            # It can't be told which line is to blame: one that hangs a task somewhere else.
            moved = [row for row in existing if row.one and "parent" in row.one.changed]
            for row in moved or rows:
                self._refuse(row, refusal.reasons)
            return False
        for row in rows:
            self._refuse(row, self._among_others(row))
        if any(row.errors for row in rows):
            return False
        self._finish(new, existing)
        return True

    def _refuse(self, row, reasons):
        for _, reason in reasons:
            row.refuse(reason)

    def _read_again(self, rows):
        """As they are now, because the round before has changed what was in memory"""
        tasks = Task.objects.select_related(
            "project", "type", "status", "assignee", "team", "created_by", "stretch", "milestone"
        )
        numbers, found = [row.task.pk for row in rows], {}
        for i in range(0, len(numbers), 500):
            found |= tasks.in_bulk(numbers[i : i + 500])
        for row in rows:
            row.done, row.one = found.get(row.task.pk), None
            if not row.done or row.done.version != row.task.version:
                row.refuse(say("Somebody is changing this task at the moment. Try it again."))

    def _make(self, rows):
        values_of, ready = [], []
        for row in rows:
            row.one = None
            try:
                values = dict(_on_working_days(self.project, None, row.values)[0])
            except Refused as refusal:
                self._refuse(row, refusal.reasons)
                continue
            values["given_to"] = values.pop("assignee", None)
            values.pop("parent", None)
            # Where there are steps, it goes from "new" to its status by one of them, see _change.
            if row.status and not self._steps_of(values["type"]):
                values["status"] = row.status
                if row.status.pk == Status.DONE:
                    values["percent"] = 100
            values.setdefault("status", self._new_status)
            values_of.append(values)
            ready.append(row)
        for row, task in zip(ready, make_tasks(self.project, self.user, values_of), strict=True):
            row.done = task
        Value.objects.bulk_create(
            [
                Value(task=row.done, field=own, raw=raw)
                for row in ready
                for own, raw in row.own_values.items()
            ],
            batch_size=500,
        )
        Watcher.objects.bulk_create(
            [Watcher(task=row.done, user=row.done.assignee) for row in ready if row.done.assignee],
            batch_size=500,
        )
        inside = [row for row in ready if row.parent]
        for row in inside:
            if above := self._parent_of(row):
                row.done.parent = above
        Task.objects.bulk_update([row.done for row in inside], ["parent"], batch_size=500)

    def _parent_of(self, row):
        return getattr(row.parent, "done", None) if isinstance(row.parent, Row) else row.parent

    def _steps_of(self, kind):
        if not hasattr(self, "_steps"):
            self._steps = {}
        if kind.pk not in self._steps:
            self._steps[kind.pk] = bool(steps_of(kind.pk))
        return self._steps[kind.pk]

    @property
    def _new_status(self):
        return next(one for one in self.checking.statuses if one.pk == Status.NEW)

    def _change(self, rows):
        """What is inside others comes first: a parent can only be closed after its subtasks. Those
        that were refused get another chance as long as something changes, because a line can depend
        on what another one changes."""
        depth = {id(row): self._depth(row) for row in rows}
        waiting = sorted(rows, key=lambda row: -depth[id(row)])
        while waiting:
            refused = []
            for row in waiting:
                if row.is_new:
                    values, own_values = {"status": row.status}, {}
                else:
                    values, own_values = dict(row.values), row.own_values
                    if "parent" in values:
                        values["parent"] = self._parent_of(row)
                try:
                    with transaction.atomic():
                        row.one = change_alone(
                            row.done, self.user, values, own_values, teller=self.teller
                        )
                except Refused as refusal:
                    row.done = self._fresh(row.done)
                    refused.append((row, refusal.reasons))
            if len(refused) == len(waiting):
                for row, reasons in refused:
                    self._refuse(row, reasons)
                return
            waiting = [row for row, _ in refused]

    def _fresh(self, task):
        return Task.objects.select_related(
            "project", "type", "status", "assignee", "team", "created_by", "stretch", "milestone"
        ).get(pk=task.pk)

    def _depth(self, row):
        depth, above = 0, row.parent
        while above:
            depth += 1
            above = above.parent
        return depth

    def _close_above(self, rows):
        """A type can want that the task above is closed after its last subtask."""
        if not TaskType.objects.exclude(after_subtasks=None).exists():
            return
        for row in sorted(rows, key=self._depth, reverse=True):
            if not row.one and row.done.parent_id and not row.done.is_open:
                task = self._fresh(row.done)
                try:
                    with transaction.atomic():
                        _tasks_above(task, self.user)
                except Refused as refusal:
                    self._refuse(row, refusal.reasons)

    def _among_others(self, row):
        task, net = row.done, self.net
        if not row.is_new:
            return refusals_among_others(net, row.one, self.user) if row.one else []
        refusals = _done_above(net, task, "parent") + _too_early(net, task, self.user)
        if task.status.finished:
            if len(net.nodes[task.pk].children):
                refusals += _in_the_way(net, task, self.user)
        if task.parent_id:
            refusals += _milestone_refusals(task, None, None, {"milestone", "parent"})
        return refusals

    def _finish(self, new, existing):
        net, made = self.net, {row.done.pk for row in new}
        changed = [row for row in existing if row.one and "parent" in row.one.changed]
        # As _new_parents does it for a single one
        before = self.snapshot.with_subtasks
        for pk in {row.done.parent_id for row in (*new, *changed)} - before - made - {None}:
            net.nodes[pk].version += 1
            Task.objects.filter(pk=pk).update(version=net.nodes[pk].version)
        for pk in {row.one.old_parent for row in changed} - {None}:
            _new_parents(net, None, pk)
        # How the new ones hang together isn't a change of theirs, so it isn't in their history.
        for node, values in list(net.changed()):
            if node.pk in made:
                Task.objects.filter(pk=node.pk).update(**values)
                node.before |= values
        net.moved -= made
        days = [row for row in existing if row.one and row.one.changed & {"start", "due"}]
        _write(net, self.user, typed=[row.done.pk for row in days])
        for row in existing:
            if (
                row.one
                and "status" in row.one.changed
                and not row.done.is_open
                and row.done.repeat_id
            ):
                from tasks.repeats import after_closing

                after_closing(row.done, self.user)
        self._tell(new)

    def _tell(self, rows):
        """One message for each person, however many tasks they have now. Only who is mentioned hears
        of the single task."""
        given = defaultdict(list)
        for row in rows:
            task = row.done
            if task.assignee_id:
                given[task.assignee_id].append(f"{task.pk} “{task.title}”")
            if found := mentioned(task.description):
                TaskNews(task, self.user, self.teller)._send(
                    defaultdict(set), found, lines=[say("This is a new task.")], is_change=True
                )
        for person, names in given.items():
            more = [say("{count} more", count=len(names) - MANY)] if len(names) > MANY else []
            self.teller.tell(
                {person: {Reason.GIVEN}},
                project=self.project,
                lines=[
                    say(
                        "New tasks for you, from the file {name}: {names}",
                        name=self.name,
                        names=listed(names[:MANY] + more),
                    )
                ],
            )
