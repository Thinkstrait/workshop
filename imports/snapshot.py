"""What an import has touched, and how it was before. It is kept as long as the import can be undone:

{"made": {number: version}, "touched": {number: {"version": after the import, "was": before it,
"old": {field: value}, "own": {number of the field: raw value}}}}

Not only the tasks of the file are touched: others move because they follow, or are sums of theirs."""

from collections import defaultdict

from tasks.fields import as_text
from tasks.models import Task, Value

# As in the database
LIGHT = [
    "type_id", "status_id", "priority", "assignee_id", "team_id", "start", "due", "length",
    "estimate", "percent", "parent_id", "stretch_id", "reference",
]  # fmt: skip
TEXTS = ["title", "description"]


def _in_parts(numbers, size=500):
    numbers = list(numbers)
    return (numbers[i : i + size] for i in range(0, len(numbers), size))


def _rows(numbers=None):
    """{number: {field: value}}, of all tasks or of some of them with their texts"""
    if numbers is None:
        return {row["pk"]: row for row in Task.objects.order_by().values("pk", "version", *LIGHT)}
    found = {}
    for part in _in_parts(numbers):
        rows = Task.objects.filter(pk__in=part).order_by()
        found |= {row["pk"]: row for row in rows.values("pk", *TEXTS)}
    return found


class Snapshot:
    def __init__(self, numbers):
        """numbers: of the tasks that are going to be changed. The others can only be moved."""
        self.numbers = numbers
        self.before = _rows()
        self.with_subtasks = {row["parent_id"] for row in self.before.values()} - {None}
        for pk, texts in _rows(numbers).items():
            self.before[pk] |= texts
        self.own = self._own()

    def _own(self):
        found = defaultdict(dict)
        for part in _in_parts(self.numbers):
            values = Value.objects.filter(task__in=part).values_list("task", "field", "raw")
            for task, own, raw in values:
                found[task][str(own)] = raw
        return found

    def compare(self, made):
        """made: the numbers of the new tasks of the file"""
        after, texts, own = _rows(), _rows(self.numbers), self._own()
        touched = {}
        for pk, now in after.items():
            before = self.before.get(pk)
            if before is None:
                made = made | {pk}  # also those that a repeat has made
            elif now["version"] != before["version"]:
                now = now | texts.get(pk, {})
                touched[str(pk)] = {
                    "version": now["version"],
                    "was": before["version"],
                    "old": {
                        name: _as_json(before[name])
                        for name in now
                        if name not in ("pk", "version") and now[name] != before[name]
                    },
                    "own": {
                        name: self.own[pk].get(name, "")
                        for name, raw in own[pk].items()
                        if self.own[pk].get(name, "") != raw
                    },
                }
        return {"made": {str(pk): after[pk]["version"] for pk in made}, "touched": touched}


def _as_json(value):
    return value if value is None or isinstance(value, (int, str)) else as_text(value)
