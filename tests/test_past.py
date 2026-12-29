"""How a project stood on each day, and how long tasks take. Run: ./test.sh tests.test_past"""

import re
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from unittest.mock import patch

from django.test import SimpleTestCase

from past.how_long import Forecast, average, median, within
from tasks.models import BinnedTask, Task

from .test_custom import CustomTest


class NumbersTest(SimpleTestCase):
    def test_averages(self):
        self.assertEqual([average([1, 2, 6]), median([6, 1, 2]), median([4, 1, 2, 9])], [3, 2, 3])
        self.assertEqual((average([]), median([]), within([])), (None, None, None))
        numbers = list(range(1, 21))
        self.assertEqual(within(numbers), 17)
        self.assertEqual([within(numbers[:n]) for n in (1, 6, 7, 10)], [1, 6, 6, 9])

    def test_forecast(self):
        show = lambda weeks, open_: [
            getattr(Forecast(weeks, open_), n) for n in ("best", "middle", "worst")
        ]
        self.assertEqual(show([9, 1, 2, 3, 4, 5, 8, 0], 10), [2, 3, 5])  # 5, 4, 2 in a week
        self.assertEqual(show([0, 0, 0, 0, 0, 0, 1, 1], 3), [None, 12, None])
        self.assertEqual(show([0] * 8, 3), [None] * 3)
        self.assertEqual(show([1] * 8, 0), [0, 0, 0])


class PastTest(CustomTest):
    now = datetime(2027, 5, 1, 12, tzinfo=UTC)

    def setUp(self):
        patched = patch("django.utils.timezone.now", lambda: self.now)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()

    def at(self, day, hour=12, month=5):
        self.now = datetime(2027, month, day, hour, tzinfo=UTC)

    def days(self, first, last, project="HALL", client=None):
        """{day: (open, in progress, closed)}"""
        address = f"/p/{project}/over-time?from=2027-05-{first:02}&to=2027-05-{last:02}"
        page = (client or self.wim).get(address).content.decode()
        found = {}
        for number, row in re.findall(
            r'data-testid="day-row" data-day="2027-05-(\d\d)">(.*?)</tr>', page
        ):
            texts = re.findall(r'data-testid="(open|in-progress|closed)">(\d+)<', row)
            self.assertEqual([name for name, _ in texts], ["open", "in-progress", "closed"])
            found[int(number)] = tuple(int(text) for _, text in texts)
        return found


class OverTimeTest(PastTest):
    def test_opened_again_deleted_brought_back(self):
        a = self.new_task()
        self.at(2)
        b = self.new_task()
        self.change(a, status="in progress")
        self.at(4)
        self.change(a, status="done")
        self.change(b, status="cancelled")
        self.at(6)
        self.change(a, status="waiting")
        self.change(a, status="in progress")
        self.at(8)
        self.boss.post(f"/t/{a.pk}/delete")
        self.at(10)
        expected = {
            1: (1, 0, 0), 2: (2, 1, 0), 3: (2, 1, 0), 4: (0, 0, 2), 5: (0, 0, 2),
            6: (1, 1, 1), 7: (1, 1, 1), 8: (0, 0, 1), 9: (0, 0, 1), 10: (0, 0, 1),
        }  # fmt: skip
        self.assertEqual(self.days(1, 31), expected)
        self.boss.post(f"/p/HALL/task-bin/{BinnedTask.objects.get().pk}/bring-back")
        self.assertEqual(
            self.days(5, 10), {**{d: expected[d] for d in range(5, 10)}, 10: (1, 1, 1)}
        )
        self.boss.post(f"/t/{a.pk}/delete")
        BinnedTask.objects.all().delete()  # gone for good
        self.assertEqual(self.days(1, 10), expected)

    def test_midnight_and_what_was_made_and_deleted_on_one_day(self):
        self.at(3, 23)
        task = self.new_task()
        self.at(4, 0)
        self.change(task, status="done")
        gone = self.new_task()
        self.boss.post(f"/t/{gone.pk}/delete")
        self.assertEqual(self.days(2, 4), {2: (0, 0, 0), 3: (1, 0, 0), 4: (0, 0, 1)})

    def test_moved_to_another_project(self):
        self.join(self.roof, "boss", "manager")
        task = self.new_task(status="in progress")
        self.at(3)
        page = self.boss.post(f"/t/{task.pk}/move", {"move_project": "ROOF"}).content.decode()
        seen = re.search(r'name="seen" value="([^"]*)"', page)[1]
        self.boss.post(f"/t/{task.pk}/move", {"move_project": "ROOF", "seen": seen})
        self.assertEqual(Task.objects.get().project.key, "ROOF")
        self.at(4)
        self.assertEqual(self.days(2, 4), {2: (1, 1, 0), 3: (0, 0, 0), 4: (0, 0, 0)})
        self.assertEqual(self.days(2, 4, "ROOF"), {2: (0, 0, 0), 3: (1, 1, 0), 4: (1, 1, 0)})
        self.assertEqual(self.guest.get("/p/ROOF/over-time").status_code, 404)

    def test_a_graph_and_what_makes_no_sense(self):
        self.at(20)
        page = self.wim.get("/p/HALL/over-time").content.decode()
        self.assertEqual((page.count("<polyline"), page.count('data-testid="day-row"')), (3, 30))
        self.assertIn('data-day="2027-04-21"', page)
        for query in ("from=x", "from=2027-05-02&to=2027-05-01", "from=1900-01-01"):
            self.assertEqual(self.wim.get(f"/p/HALL/over-time?{query}").status_code, 422)
        self.assertEqual(self.days(25, 27), {})


class HowLongTest(PastTest):
    def finish(self, made, closed, begun=None, **fields):
        """The days are of May; closed can have a fraction."""
        self.at(made)
        task = self.new_task(**fields)
        if begun:
            self.at(begun)
            self.change(task, status="in progress")
        self.now = datetime(2027, 5, 1, 12, tzinfo=UTC) + timedelta(days=closed - 1)
        self.change(task, status="done")
        return task

    def row(self, name="Task", query=""):
        page = self.wim.get(f"/p/HALL/how-long?{query}").content.decode()
        row = re.search(rf'data-type="{name}">(.*?)</tr>', page, re.DOTALL)[1]
        names = "average median within-85 work-average work-median work-within-85".split()
        self.answers = [
            (found := re.search(rf'data-testid="{n}">(\d+)<', page)) and int(found[1])
            for n in ("best", "middle", "worst")
        ]
        return [re.search(rf'data-testid="{n}">([^<]*)<', row)[1] for n in names]

    def test_days(self):
        self.finish(1, 3, begun=2)
        self.finish(1, 4.5)
        again = self.finish(1, 5, begun=2)
        self.at(6)
        self.change(again, status="in progress")
        self.at(7)
        self.assertEqual(self.row(), ["2.8", "2.8", "3.5", "1.0", "1.0", "1.0"])
        self.at(11)
        self.change(again, status="done")
        self.assertEqual(self.row(), ["5.2", "3.5", "10.0", "5.0", "5.0", "9.0"])
        self.finish(12, 13, type="Defect", status="new")
        self.change(self.new_task(), status="cancelled")
        self.assertEqual(self.row("Defect"), ["1.0"] * 3 + [""] * 3)
        self.assertEqual(self.row(query="from=2027-05-05&to=2027-05-05"), ["3.5"] * 3 + [""] * 3)
        self.assertEqual(self.row(query="from=2027-05-06&to=2027-05-10"), [""] * 6)
        self.assertEqual(self.row(query="from=&to=")[0], "5.2")

    def test_another_status_that_means_finished(self):
        self.admin.post("/statuses", {"name": "accepted", "closed": "on"})
        task = self.finish(1, 3)
        self.at(9)
        self.change(task, status="accepted")
        self.assertEqual(self.row()[0], "2.0")

    def test_forecast(self):
        self.join(self.hall, "wim", "manager")
        self.at(1)
        tasks = [self.new_task() for _ in range(20)]
        self.now = datetime(2027, 6, 30, 23, tzinfo=UTC)
        for name in ("wim", "boss"):
            getattr(self, name).force_login(self.user(name))
        today = self.now
        # In each of the last weeks, the present one first; and what is a day too old
        for week, count in enumerate((2, 1, 3, 1, 2, 0, 0, 1)):
            for i in range(count):
                self.now = today - timedelta(days=7 * week + (6 if i else 0))
                self.change(tasks.pop(), status="done")
        self.now = today - timedelta(days=56)
        self.change(tasks.pop(), status="done")
        self.now = today
        self.row()
        # 9 are open. Sorted 0 0 1 1 1 2 2 3: third best 2, on average 1.25, third worst 1
        self.assertEqual(self.answers, [5, 8, 9])
        self.assertEqual(Fraction(9) / Fraction(10, 8), Fraction(36, 5))
