"""Points, stretches, the store, the board and the days of the running stretch. Run: ./test.sh"""

import re
from datetime import timedelta
from html import unescape
from unittest import mock

from django.utils import timezone

from tasks.models import POINTS, Stretch, Task

from .test_boards import BoardsTest
from .test_rules import TASK


class StretchTest(BoardsTest):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()

    def day(self, offset):
        return (self.today + timedelta(days=offset)).isoformat()

    def plan(self, name, first=0, last=None):
        """first, last: days from today"""
        last = first + 13 if last is None else last
        entries = {"name": name, "first": self.day(first), "last": self.day(last)}
        answer = self.boss.post("/p/HALL/stretches", entries)
        self.assertRedirects(answer, "/p/HALL/stretches", msg_prefix=self.error(answer) or "")
        return Stretch.objects.get(name=name)

    def go(self, stretch, what, client=None):
        return (client or self.boss).post(f"/p/HALL/stretches/{stretch.pk}/{what}")

    def start(self, stretch):
        self.assertRedirects(self.go(stretch, "start"), "/p/HALL/stretches")

    def finish(self, stretch):
        self.assertRedirects(self.go(stretch, "finish"), "/p/HALL/stretches")

    def put(self, task, stretch, client=None):
        return (client or self.wim).post(
            f"/p/HALL/store/{task.pk}", {"stretch": stretch, "version": task.version}
        )

    def up(self, task):
        answer = self.wim.post(f"/p/HALL/store/{task.pk}/up")
        self.assertEqual(answer.status_code, 302)

    def store(self):
        page = self.wim.get("/p/HALL/stretches").content.decode()
        rows = re.findall(r'data-testid="store-row".*?</tr>', page, re.DOTALL)
        return [unescape(re.search(r'/t/\d+">(.*?)</a>', row)[1]) for row in rows]

    def shown(self, testid):
        return self.on_page("/p/HALL/stretches", testid, self.boss)

    def row(self, name):
        """{testid: text} of what is in the row of this stretch"""
        page = self.boss.get("/p/HALL/stretches").content.decode()
        rows = re.findall(r'data-testid="stretch-row".*?</tr>', page, re.DOTALL)
        row = next(row for row in rows if f"<b>{name}</b>" in row)
        return dict(re.findall(r'data-testid="([^"]*)"[^>]*>([^<]*)<', row))

    def in_stretch(self, stretch):
        return {task.title for task in Task.objects.filter(stretch=stretch)}


class PointsTest(StretchTest):
    def test_only_these(self):
        for points in ["", *map(str, POINTS)]:
            task = self.new_task(points=points)
            self.assertEqual(task.points, int(points) if points else None)
        for points in ("4", "-1", "1.5", "x", "21"):
            self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"points": points}), "Points")
            self.refuse(self.edit(task, points=points), "Points")

    def test_change(self):
        self.plan("One")
        task = self.new_task(points="3")
        self.change(task, points="5", stretch="One")
        self.assertEqual(
            self.on_page(f"/t/{task.pk}", "change-row", self.rita)[0].split("wim ")[1],
            "Stretch – One",
        )
        self.assertEqual(self.on_page(f"/t/{task.pk}", "points", self.rita), ["5"])
        # A script that doesn't know these fields leaves them alone.
        task = Task.objects.get(pk=task.pk)
        self.assertEqual(self.save(self.wim, task, title="Other").status_code, 302)
        task = Task.objects.get(pk=task.pk)
        self.assertEqual((task.title, task.points, task.stretch.name), ("Other", 5, "One"))
        self.change(task, points="", stretch="")
        task = Task.objects.get(pk=task.pk)
        self.assertEqual((task.points, task.stretch), (None, None))
        self.refuse(self.edit(task, stretch="Nonsense"), "Stretch: choose one")

    def test_copy(self):
        self.plan("One")
        task = self.new_task(points="3", stretch="One")
        self.wim.post(f"/t/{task.pk}/copy")
        copy = Task.objects.latest("pk")
        self.assertEqual((copy.points, copy.stretch), (3, None))


class PlanTest(StretchTest):
    def test_refused(self):
        self.plan("One", 0, 13)

        def entries(name, first, last):
            return {"name": name, "first": first, "last": last}

        for name, first, last, reason in (
            ("", self.day(20), self.day(21), "needs a name"),
            ("one", self.day(20), self.day(21), "already a stretch"),
            ("x", "", self.day(21), "needs a first day"),
            ("x", self.day(20), "", "needs a last day"),
            ("x", "1.2.2027", self.day(21), "enter a day"),
            ("x", self.day(21), self.day(20), "can't be before"),
            ("x", self.day(13), self.day(20), "overlap with “One”"),
            ("x", self.day(-5), self.day(0), "overlap with “One”"),
            ("x", self.day(3), self.day(4), "overlap with “One”"),
            ("x", self.day(-3), self.day(40), "overlap with “One”"),
        ):
            self.refuse(self.boss.post("/p/HALL/stretches", entries(name, first, last)), reason)
        self.plan("Two", 14)
        self.plan("Zero", -14)
        self.admin.post("/p/ROOF/stretches", entries("One", self.day(0), self.day(13)))
        self.assertEqual(Stretch.objects.count(), 4)

    def test_rights(self):
        one = self.plan("One")
        for what in ("start", "finish", "delete"):
            self.assertEqual(self.go(one, what, self.wim).status_code, 403)
        self.assertEqual(self.wim.get(f"/p/HALL/stretches/{one.pk}").status_code, 403)
        answer = self.wim.post("/p/HALL/stretches", {"name": "x"})
        self.assertRefused(answer, "manager", 403)
        task = self.new_task()
        self.assertEqual(self.put(task, "One", self.rita).status_code, 403)
        self.assertEqual(self.rita.post(f"/p/HALL/store/{task.pk}/up").status_code, 403)
        self.assertEqual(self.on_page("/p/HALL/stretches", "up", self.rita), [])
        self.assertEqual(self.on_page("/p/HALL/stretches", "start-stretch"), [])

    def test_edit_and_delete(self):
        one = self.plan("One")
        self.plan("Two", 20)
        task = self.new_task(stretch="One")
        address = f"/p/HALL/stretches/{one.pk}"
        entries = {"name": "First", "first": self.day(1), "last": self.day(20)}
        self.refuse(self.boss.post(address, entries), "overlap")
        self.boss.post(address, entries | {"last": self.day(19)})
        self.assertEqual(self.on_page(f"/t/{task.pk}", "stretch", self.rita), ["First"])
        self.go(one, "delete")
        self.assertEqual(self.store(), [task.title])
        two = Stretch.objects.get()
        self.start(two)
        self.refuse(self.go(two, "delete"), "can't be deleted")

    def test_only_one_runs(self):
        one, two = self.plan("One"), self.plan("Two", 14)
        self.assertEqual(self.shown("start-stretch"), ["Start", "Start"])
        self.start(one)
        self.assertEqual(self.shown("start-stretch"), [])
        self.assertEqual(self.shown("finish-stretch"), ["Finish"])
        self.refuse(self.go(two, "start"), "“One” is still running")
        self.refuse(self.go(one, "start"), "already")
        self.refuse(self.go(two, "finish"), "isn't running")
        self.finish(one)
        self.refuse(self.go(one, "finish"), "isn't running")
        self.start(two)
        self.assertEqual(self.boss.get(f"/p/HALL/stretches/{one.pk}").status_code, 404)


class StoreTest(StretchTest):
    def test_order(self):
        a, b, c = (self.new_task(title=title) for title in "ABC")
        self.up(c)
        self.assertEqual(self.store(), ["A", "C", "B"])
        self.up(c)
        self.up(c)
        self.assertEqual(self.store(), ["C", "A", "B"])
        self.change(a, status="in progress")  # stays where it is
        self.new_task(title="D")
        self.assertEqual(self.store(), ["C", "A", "B", "D"])
        self.plan("One")
        self.assertEqual(self.put(a, "One").status_code, 302)
        self.assertEqual(self.store(), ["C", "B", "D"])
        self.up(b)
        self.assertEqual(self.store(), ["B", "C", "D"])
        self.change(c, status="done")
        self.assertEqual(self.store(), ["B", "D"])
        self.refuse(self.put(b, "Nonsense"), "Stretch: choose one")

    def test_somebody_else_was_quicker(self):
        self.plan("One"), self.plan("Two", 14)
        task = self.new_task()
        self.put(task, "One", self.boss)
        self.refuse(self.put(task, "Two"), "boss has changed this to “One”")


class RunTest(StretchTest):
    def test_from_the_plan_to_the_end(self):
        one = self.plan("One")
        tasks = {
            title: self.new_task(title=title, points=points, stretch="One")
            for title, points in (("A", "5"), ("B", "3"), ("C", "8"), ("D", ""))
        }
        self.assertEqual(self.row("One")["points-sum"], "16")
        self.start(one)
        self.new_task(title="E", points="2", stretch="One")  # added
        self.change(tasks["C"], points="13")  # 5 more
        gone = self.new_task(title="F", points="13", stretch="One")
        self.change(gone, stretch="")
        self.change(tasks["B"], status="done")
        self.change(tasks["A"], status="cancelled")
        two = self.plan("Two", 14)
        self.finish(one)
        row = self.row("One")
        self.assertEqual([row[name] for name in ("planned", "finished", "added")], ["16", "3", "7"])
        self.assertEqual(self.in_stretch(one), {"A", "B"})
        self.assertEqual(self.in_stretch(two), {"C", "D", "E"})
        self.assertEqual(self.shown("average"), ["3.0"])
        # What happens later doesn't change what was.
        self.change(tasks["B"], points="13")
        self.assertEqual(self.row("One")["finished"], "3")
        # The page of a task that was finished there still can be saved, but opened again it
        # has to be planned again.
        self.change(tasks["B"], title="B2")
        self.assertEqual(self.in_stretch(one), {"A", "B2"})
        self.change(tasks["B"], status="in progress")
        self.assertIn("B2", self.store())
        self.refuse(self.edit(tasks["B"], stretch="One"), "Stretch: choose one")

    def test_back_to_the_top_of_the_store(self):
        one = self.plan("One")
        self.plan("Zero", -20)  # lies before it, so it isn't the next one
        a, b, c = (self.new_task(title=title) for title in "ABC")
        self.new_task(title="D")
        self.up(c)
        self.up(c)
        for task in (a, b, c):
            self.put(task, "One")
        self.assertEqual(self.store(), ["D"])
        self.start(one)
        self.change(a, status="done")
        self.finish(one)
        self.assertEqual(self.store(), ["C", "B", "D"])

    def test_average_and_warning(self):
        self.assertEqual(self.shown("average"), ["–"])
        for i, points in enumerate(("13", "1", "2", "5")):
            stretch = self.plan(f"S{i}", -100 + 14 * i)
            self.assertNotIn("warning", self.row(f"S{i}") if i == 0 else {})
            task = self.new_task(points=points, stretch=stretch.name)
            self.start(stretch)
            self.change(task, status="done")
            self.finish(stretch)
        self.assertEqual(self.shown("average"), ["2.7"])
        self.plan("Next")
        self.new_task(points="2", stretch="Next")
        self.assertNotIn("warning", self.row("Next"))
        task = self.new_task(points="1")
        self.assertIn("more than the average", self.notes(self.put(task, "Next")))
        self.assertIn("than the average", self.row("Next")["warning"])
        answer = self.wim.post(
            "/p/HALL/new-task", TASK | {"title": "x", "points": "1", "stretch": "Next"}
        )
        self.assertIn("more than the average", self.notes(answer))
        self.start(Stretch.objects.get(name="Next"))
        self.assertNotIn("warning", self.row("Next"))

    def test_board(self):
        self.assertContains(self.wim.get("/p/HALL/stretch-board"), "No stretch is running")
        self.refuse(self.drop(None, self.new_task(title="Out"), "done"), "isn't running")
        one = self.plan("One")
        a = self.new_task(title="A", stretch="One")
        self.start(one)
        names = "new,in progress,waiting,done,cancelled,ordered,to be checked,delivered".split(",")
        self.assertEqual(self.cards(None), {name: [] for name in names} | {"new": ["A"]})
        self.add(None, "B", "in progress")
        self.assertEqual(self.in_stretch(one), {"A", "B"})
        self.limit(None, "in progress", "1")
        self.change(Task.objects.get(title="Out"), status="in progress")  # not on this board
        self.assertEqual(self.on_page("/p/HALL/stretch-board", "too-many"), [])
        self.refuse(self.drop(None, a, "in progress"), "is full")
        self.dropped(None, a, "delivered")
        self.assertEqual(self.cards(None)["delivered"], ["A"])
        self.refuse(self.drop(None, Task.objects.get(title="Out"), "done"), "any more")
        self.assertEqual(self.on_page("/p/HALL/boards", "open"), [])


class DaysTest(StretchTest):
    def at(self, offset):
        moment = self.now + timedelta(days=offset)
        return mock.patch("django.utils.timezone.now", return_value=moment)

    def days(self):
        rows = self.on_page("/p/HALL/stretch-days", "day-row")
        points = self.on_page("/p/HALL/stretch-days", "open-points")
        return [(row.split()[0], int(p)) for row, p in zip(rows, points, strict=True)]

    def test_days(self):
        self.now = timezone.now()
        with self.at(-10):
            one = self.plan("One", -7, 3)
            a = self.new_task(points="5", stretch="One")
            b = self.new_task(points="3", stretch="One")
        with self.at(-5):
            self.start(one)
        with self.at(-4):
            self.change(a, status="done")
        with self.at(-3):
            c = self.new_task(points="8", stretch="One")
            self.change(b, points="2")
        with self.at(-2):
            self.change(a, status="in progress")
            self.change(c, stretch="")
        with self.at(-1):
            self.change(a, status="cancelled")
        expected = [8, 8, 8, 3, 10, 7, 2, 2]
        self.assertEqual(self.days(), [(self.day(i - 7), p) for i, p in enumerate(expected)])
        self.change(b, status="done")
        self.assertEqual(self.days()[-1], (self.day(0), 0))
        self.finish(one)
        self.assertEqual(self.days(), [])

    def test_before_it_begins(self):
        one = self.plan("One", 2)
        self.start(one)
        self.assertEqual(self.days(), [])
