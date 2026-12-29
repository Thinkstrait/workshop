"""Working days, holidays, the timelines, planning again, saved plans. Run: ./test.sh

May 2027: the 1st is a Saturday, so the Mondays are the 3rd, 10th, 17th, 24th and 31st."""

import random
import re
from copy import deepcopy
from datetime import date, timedelta
from html import unescape

from django.test import SimpleTestCase

from custom.models import Fixed, Status, TaskType
from projects.models import Holiday, Project
from projects.workdays import WorkDays
from tasks.critical import end_of, slack_in
from tasks.fields import days_of, entries_of
from tasks.models import Relation, Task
from tasks.network import Network

from .test_rules import TASK
from .test_structure import StructureTest, day


class WorkDaysTest(SimpleTestCase):
    def test_like_counting_by_hand(self):
        begin = date(2027, 4, 20)
        days = [begin + timedelta(n) for n in range(60)]
        for week in ("12345", "7", "1234567", "135"):
            holidays = {date(2027, 5, 6): "A", date(2027, 5, 7): "B", date(2027, 5, 9): "C"}
            work = WorkDays(week, holidays)
            good = [d for d in days if str(d.isoweekday()) in week and d not in holidays]
            for d in days[:40]:
                self.assertEqual(work.works(d), d in good)
                self.assertEqual(work.on_or_after(d), next(g for g in good if g >= d))
                if d >= good[0]:
                    self.assertEqual(work.on_or_before(d), [g for g in good if g <= d][-1])
                for last in days[5:40:7]:
                    if last >= d:
                        count = sum(d <= g <= last for g in good)
                        self.assertEqual(work.count(d, last), count)
                first = [g for g in good if g >= d]
                self.assertEqual(work.last_of(d, 3), first[2])
                self.assertEqual(work.shift(d, 2), first[2])

    def test_end_of_the_calendar(self):
        with self.assertRaises(OverflowError):
            WorkDays("12345", {}).last_of(date(9999, 12, 30), 5)


class TimelineTest(StructureTest):
    def setUp(self):
        super().setUp()
        Project.objects.update(works_on="12345")

    def holiday(self, *numbers):
        for number in numbers:
            answer = self.admin.post("/holidays", {"day": day(number), "name": f"Day {number}"})
            self.assertEqual(answer.status_code, 302, self.error(answer))

    def task(self, first=None, last=None, project="HALL", **fields):
        if first:
            fields["start"] = day(first)
        if last:
            fields["due"] = day(last)
        return self.new_task(project, **fields)

    def follow(self, second, first, gap=""):
        self.linked(second, "follows", first, gap=gap)

    def length(self, task):
        return Task.objects.get(pk=task.pk).length

    def page(self, address="/p/HALL/timeline", client=None):
        return (client or self.wim).get(address).content.decode()

    def bars(self, address="/p/HALL/timeline", client=None, key="data-task"):
        found = {}
        for tag in re.findall(r'<div [^>]*data-testid="bar"[^>]*>', self.page(address, client)):
            entries = dict(re.findall(r'(data-[a-z]+)="([^"]*)"', tag))
            found[entries[key]] = entries
        return found

    def slacks(self):
        found = re.findall(
            r'data-testid="line-row" data-task="(\d+)".*?data-testid="slack">([^<]*)<',
            self.page(),
            re.DOTALL,
        )
        return {int(pk): text for pk, text in found}

    def move(self, task, by, pull=False, client=None, version=None):
        version = version or Task.objects.get(pk=task.pk).version
        entries = {"number": task.pk, "version": version, "by": by, "pull": int(pull)}
        return (client or self.wim).post("/p/HALL/timeline/move", entries)

    def moved(self, *args, **kwargs):
        answer = self.move(*args, **kwargs)
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def plan_rows(self, client=None):
        page = self.page("/p/HALL/plan-again", client)
        rows = re.findall(r'data-testid="move-row" data-task="(\d+)">(.*?)</tr>', page, re.DOTALL)
        cells = {}
        for pk, row in rows:
            texts = re.findall(r'data-testid="(?:old|new)-(?:start|end)">([^<]*)<', row)
            cells[int(pk)] = tuple(int(text[-2:]) if text else None for text in texts)
        return cells

    def confirm(self, client=None):
        page = self.page("/p/HALL/plan-again", client)
        mark = re.search(r'name="fingerprint" value="(\w+)"', page)[1]
        return (client or self.wim).post("/p/HALL/plan-again", {"fingerprint": mark})


class LengthTest(TimelineTest):
    def test_typed_free_days(self):
        self.assertEqual(self.days(self.task(1, 9)), (3, 7))  # Saturday to Sunday of the next week
        self.assertEqual(self.days(self.task(first=2)), (3, None))
        self.assertEqual(self.days(self.task(last=2)), (None, 0))
        answer = self.wim.post("/p/HALL/new-task", TASK | {"start": day(8), "due": day(9)})
        self.refuse(answer, "no working day")
        task = self.task(3, 7)
        self.refuse(self.edit(task, start=day(8)), "")
        self.assertEqual(self.days(task), (3, 7))
        self.change(task, due=day(16))
        self.assertEqual(self.days(task), (3, 14))
        self.assertIn("free day", self.edit(task, start=day(9)) and self.page(f"/t/{task.pk}"))
        self.assertEqual(self.days(task), (10, 14))

    def test_length_instead_of_last_day(self):
        task = self.task(5, days="5")
        self.assertEqual(self.days(task), (5, 11))
        self.assertEqual(self.days(self.task(1, days="1")), (3, 3))
        self.assertEqual(self.days(self.task(5, 6, days="9")), (5, 6))  # the last day counts
        page = self.page(f"/t/{task.pk}")
        self.assertRegex(page, r'name="days" value="5"[^>]*data-testid="days"')
        self.change(task, days="3")
        self.assertEqual((self.days(task), self.length(task)), ((5, 7), 3))
        self.change(task, days="4", due="")
        self.assertEqual(self.days(task), (5, 10))
        self.change(task, days="9", due=day(6))
        self.assertEqual(self.days(task), (5, 6))
        self.change(task, days="2", start=day(6))
        self.assertEqual(self.days(task), (6, 6))  # 2 is what it was, so it doesn't count
        self.change(task, days="2")
        self.assertEqual(self.days(task), (6, 7))
        self.change(task, days="2", due="")  # not changed: there is just no last day any more
        self.assertEqual((self.days(task), self.length(task)), ((6, None), None))
        self.refuse(self.edit(task, days="0"), "whole number")
        self.refuse(self.edit(task, days="x"), "whole number")
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"days": "3"}), "first day")

    def test_parent(self):
        top = self.task()
        self.task(3, 4, parent=top.pk)
        self.task(12, 13, parent=top.pk)
        page = self.page(f"/t/{top.pk}")
        field = re.search(r'<input[^>]*data-testid="days"[^>]*>', page)[0]
        self.assertIn('value="9"', field)
        self.assertIn("disabled", field)
        self.refuse(self.edit(top, days="3"), "calculated")
        self.change(top, days="9", title="Same")
        texts = self.on_page(f"/t/{top.pk}", "days", self.rita)
        self.assertEqual(texts[0], "9")

    def test_later_holiday_changes_nothing_by_itself(self):
        task = self.task(3, 7)
        opened = entries_of(task) | {"version": task.version, "days": "5", "days_seen": "5"}
        self.holiday(5, 7)
        answer = self.wim.post(f"/t/{task.pk}", opened | {"title": "New title"})
        self.assertEqual(answer.status_code, 302)
        task.refresh_from_db()
        self.assertEqual((task.title, self.days(task), task.length), ("New title", (3, 7), 5))
        self.assertEqual(days_of(task), 3)
        self.assertIn("was given 5 working days", self.page(f"/t/{task.pk}"))

    def test_when_somebody_else_has_set_the_days(self):
        task = self.task(3, 7)
        opened = entries_of(task) | {"version": task.version, "days": "5", "days_seen": "5"}
        self.change(task, client=self.admin, start=day(5))
        answer = self.wim.post(f"/t/{task.pk}", opened | {"title": "x"})
        self.refuse(answer, "Not saved", status=409)
        self.assertEqual(answer.context["not_taken"], [])
        self.assertRegex(answer.content.decode(), r'name="days" value="3"')
        answer = self.wim.post(f"/t/{task.pk}", opened | {"days": "8"})
        self.assertEqual(answer.context["not_taken"], [("Working days", "8")])

    def test_fixed_last_day(self):
        Fixed.objects.create(type=TaskType.objects.first(), status_id=Status.WAITING, builtin="due")
        task = self.task(3, 7)
        self.change(task, status="waiting")
        self.refuse(self.edit(task, days="3"), "can't be changed")
        self.refuse(self.move(task, 7), "can't be changed")
        self.assertEqual(self.days(task), (3, 7))

    def test_followers(self):
        a, b = self.task(3, 7), self.task(3, 7)
        self.follow(b, a)
        self.assertEqual(self.days(b), (10, 14))
        self.change(a, due=day(11))  # Wednesday to Tuesday, over the weekend
        self.assertEqual(self.days(b), (12, 18))
        # Plaster also dries on Sundays: Friday + 3 days is Monday, so it goes on on Tuesday.
        c, d = self.task(6, 7), self.task(3, 4)
        self.follow(d, c, gap=3)
        self.assertEqual(self.days(d), (11, 12))
        e = self.task(3, 3)
        self.follow(e, c, gap=1)
        self.assertEqual(self.days(e), (10, 10))
        self.refuse(self.edit(d, start=day(10)), day(11))
        self.refuse(self.edit(d, start=day(8)), day(11))

    def test_whole_parent_keeps_its_working_days(self):
        a, top = self.task(3, 4), self.task()
        x, y = self.task(5, 6, parent=top.pk), self.task(7, 11, parent=top.pk)
        self.follow(top, a)
        self.change(a, due=day(6))
        self.assertEqual([self.days(t) for t in (x, y, top)], [(7, 10), (11, 13), (7, 13)])

    def test_unrelated_change_does_not_plan_again(self):
        a, b = self.task(3, 7), self.task(10, 11)
        self.follow(b, a)
        self.holiday(10)
        self.task(3, 3)
        self.assertEqual(self.days(b), (10, 11))
        self.change(a, due=day(10 + 1))
        self.assertEqual(self.days(b), (12, 13))

    def test_moving_in_a_list(self):
        task = self.task(3, 7)
        change = {"pick": f"{task.pk}:{task.version}", "move_days": "3"}
        page = self.page("/p/HALL/tasks")
        name = re.search(r'<input[^>]*data-testid="pick"[^>]*>', page)[0]
        entry = re.search(r'name="(\w+)"', name)[1], re.search(r'value="([^"]*)"', name)[1]
        self.wim.post("/p/HALL/tasks/change", change | {entry[0]: entry[1]})
        self.assertEqual(self.days(task), (6, 12))


class SettingsTest(TimelineTest):
    def test_holidays(self):
        self.assertEqual(self.wim.get("/holidays").status_code, 403)
        self.assertEqual(self.wim.post("/holidays", {"day": day(5), "name": "x"}).status_code, 403)
        self.holiday(6)
        self.refuse(self.admin.post("/holidays", {"day": day(6), "name": "x"}), "already")
        self.refuse(self.admin.post("/holidays", {"day": "6.5.", "name": ""}), "a day like", "name")
        rows = self.on_page("/holidays", "holiday-row", self.admin)
        self.assertEqual(len(rows), 1)
        self.assertIn("Day 6", rows[0])
        address = f"/holidays/{Holiday.objects.get().pk}/remove"
        self.assertEqual(self.wim.post(address).status_code, 403)
        self.admin.post(address)
        self.assertFalse(Holiday.objects.exists())

    def test_days_of_the_week(self):
        page = self.page("/p/HALL/settings", self.admin)
        boxes = re.findall(
            r'<label[^>]*><input[^>]*data-testid="works-on"[^>]*> (\w+)</label>', page
        )
        self.assertEqual(boxes[0], "Monday")
        ticked = re.findall(r'<input[^>]*data-testid="works-on"[^>]*checked[^>]*>', page)
        self.assertEqual((len(boxes), len(ticked)), (7, 5))
        project = Project.objects.get(key="HALL")
        entries = {"name": "Town hall", "public": "on", "version": project.version}
        entries |= {"use_type": [t.pk for t in TaskType.objects.all()], "days_shown": "1"}
        answer = self.admin.post("/p/HALL/settings", entries)
        self.refuse(answer, "at least one day")
        answer = self.admin.post("/p/HALL/settings", entries | {"works_on": ["6", "1"]})
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(Project.objects.get(key="HALL").works_on, "16")
        self.assertEqual(self.days(self.task(2, days="3")), (3, 10))
        self.assertEqual(self.days(self.task(2, days="3", project="ROOF")), (3, 5))


class BarsTest(TimelineTest):
    def test_what_is_there(self):
        top = self.task(title="Top")
        sub = self.task(3, 7, title="Sub", parent=top.pk)
        after = self.task(10, 11, title="After <b>")
        only = self.task(first=12)
        self.task(title="Loose")
        self.follow(after, top)
        self.linked(sub, "blocks", only)
        bars = self.bars()
        self.assertEqual(set(bars), {str(t.pk) for t in (top, sub, after, only)})
        self.assertEqual(
            (bars[str(top.pk)]["data-start"], bars[str(top.pk)]["data-end"]), (day(3), day(7))
        )
        self.assertEqual(bars[str(only.pk)]["data-end"], day(12))
        page = self.page()
        links = re.findall(r'<path[^>]*data-testid="link" data-from="(\d+)" data-to="(\d+)"', page)
        wanted = {(str(top.pk), str(after.pk)), (str(sub.pk), str(only.pk))}
        self.assertEqual(set(links), wanted)
        self.assertEqual(len(self.on_page("/p/HALL/timeline", "undated-row")), 1)
        self.assertIn("Loose", self.on_page("/p/HALL/timeline", "undated-row")[0])
        width = int(re.search(r'data-day-width="(\d+)"', page)[1])
        for bar in re.findall(r'data-start="(\S+)" data-end="(\S+)"[^>]*width:(\d+)px', page):
            days = (date.fromisoformat(bar[1]) - date.fromisoformat(bar[0])).days + 1
            self.assertEqual(int(bar[2]), days * width)
        self.assertNotIn('data-testid="pull"', self.page(client=self.rita))
        self.assertNotIn('data-testid="plan-again"', self.page(client=self.rita))

    def test_other_projects(self):
        secret = self.task(3, 4, project="ROOF", title="Secret beam")
        task = self.task(5, 6)
        self.follow(task, secret)
        self.assertIn("Secret beam", self.page())
        self.assertIn(f'data-from="{secret.pk}"', self.page())
        self.assertNotIn("Secret", self.page(client=self.guest))
        self.assertNotIn(f'data-from="{secret.pk}"', self.page(client=self.guest))
        self.assertEqual(self.guest.get("/p/ROOF/timeline").status_code, 404)
        self.change(secret, start=day(5), due=day(7))
        self.assertNotIn("Secret", self.page("/p/HALL/plan-again", self.wim))

    def test_strange_days(self):
        self.task(3, 4)
        self.new_task(start="0001-01-01", due="0001-01-02")
        self.new_task(start="9999-12-30", due="9999-12-31")
        self.assertEqual(len(self.bars()), 3)
        self.assertEqual(len(self.bars("/timeline", key="data-project")), 1)

    def test_moving(self):
        task, then = self.task(3, 7), self.task(10, 11)
        self.follow(then, task)
        self.moved(task, 1)
        self.assertEqual((self.days(task), self.days(then)), ((4, 10), (11, 12)))
        self.moved(task, 4)  # to a Saturday
        self.assertEqual((self.days(task), self.days(then)), ((10, 14), (17, 18)))
        self.moved(then, 7)
        self.refuse(self.move(then, -11), "too early", day(17))
        self.assertEqual(self.days(then), (24, 25))
        self.moved(task, 3, pull=True)
        self.assertEqual((self.days(task), self.length(task)), ((10, 17), 6))
        self.moved(task, -2, pull=True)  # from Monday to Saturday, so Friday
        self.assertEqual(self.days(task), (10, 14))
        self.refuse(self.move(task, -5, pull=True), "at least one working day")
        self.refuse(self.move(task, 10**7), "calendar")
        self.refuse(self.move(task, 99999 * 30), "calendar")
        self.assertEqual(self.move(task, 1, client=self.rita).status_code, 403)
        self.assertEqual(self.move(self.task(3, 4, project="ROOF"), 1).status_code, 404)
        old = Task.objects.get(pk=task.pk).version
        self.change(task, client=self.admin, due=day(13))
        self.refuse(self.move(task, 7, version=old), "admin")

    def test_moving_half_a_task(self):
        only = self.task(last=5)
        self.moved(only, 2)
        self.assertEqual(self.days(only), (None, 7))
        self.moved(only, 3, pull=True)
        self.assertEqual((self.days(only), self.length(only)), ((7, 10), 2))

    def test_moving_a_parent(self):
        before = self.task(3, 3)
        top, outside = self.task(), self.task(12, 12)
        x, y = self.task(5, 6, parent=top.pk), self.task(7, 10, parent=top.pk)
        self.follow(y, x)
        self.follow(top, before)
        self.follow(outside, top)
        self.moved(top, 3)  # to a Saturday, so by three working days
        self.assertEqual([self.days(t) for t in (x, y, top)], [(10, 11), (12, 13), (10, 13)])
        self.assertEqual(self.days(outside), (14, 14))
        self.refuse(self.move(top, -7), "too early", day(4))
        self.assertEqual(self.days(top), (10, 13))
        self.moved(top, -6)
        self.assertEqual(self.days(top), (4, 7))
        self.refuse(self.move(top, 1, pull=True), "subtasks")
        self.assertEqual(self.length(y), 2)

    def test_all_projects(self):
        self.task(3, 7, estimate="1", percent="100")
        self.task(4, 14, estimate="3")
        self.change(self.task(3, 28), status="cancelled")
        self.task(5, 6, project="ROOF")
        bars = self.bars("/timeline", key="data-project")
        self.assertEqual(set(bars), {"HALL", "ROOF"})
        self.assertEqual((bars["HALL"]["data-start"], bars["HALL"]["data-end"]), (day(3), day(14)))
        self.assertEqual(self.on_page("/timeline", "percent"), ["25 %", "0 %"])
        self.assertEqual(set(self.bars("/timeline", self.guest, "data-project")), {"HALL"})


class CriticalTest(TimelineTest):
    def test_slack(self):
        a, b, c = self.task(3, 7), self.task(10, 14), self.task(3, 4)
        done = self.task(17, 28)
        self.follow(b, a)
        self.change(done, status="done")
        self.assertEqual(self.slacks(), {a.pk: "0", b.pk: "0", c.pk: "8", done.pk: "–"})
        bars = self.bars()
        self.assertEqual(
            [bars[str(t.pk)]["data-critical"] for t in (a, b, c, done)],
            ["true", "true", "false", "false"],
        )
        d = self.task(12, 12)
        self.follow(d, c, gap=2)  # room until Friday 14th; two days before that Tuesday 11th
        self.assertEqual((self.slacks()[c.pk], self.slacks()[d.pk]), ("5", "2"))

    def test_through_other_projects_and_closed_tasks(self):
        a, x, b = self.task(3, 4), self.task(6, 7, project="ROOF"), self.task(12, 14)
        self.follow(x, a)
        self.follow(b, x)
        self.assertEqual(self.slacks(), {a.pk: "3", b.pk: "0"})
        self.change(x, status="done")
        self.assertEqual(self.slacks(), {a.pk: "8", b.pk: "0"})

    def test_against_trying(self):
        """Moves each task day by day until the end of the project moves, in random plans."""
        chance = random.Random(7)
        hall, roof = Project.objects.get(key="HALL"), Project.objects.get(key="ROOF")
        roof.works_on = "123456"
        roof.save()
        self.holiday(6, 13)
        user = self.user("wim")
        for _ in range(25):
            Relation.objects.all().delete()
            Task.objects.exclude(parent=None).delete()
            Task.objects.all().delete()
            tops = [
                Task.objects.create(project=p, title="t", type_id=1, created_by=user)
                for p in (hall, hall, roof)
            ]
            tasks = []
            for _ in range(9):
                parent = chance.choice([None, None, *tops])
                project = parent.project if parent else chance.choice([hall, hall, hall, roof])
                first = date(2027, 5, 3) + timedelta(chance.randrange(12))
                tasks.append(
                    Task.objects.create(
                        project=project, title="t", type_id=1, created_by=user, parent=parent,
                        start=first, due=first + timedelta(chance.randrange(5)),
                    )
                )  # fmt: skip
            for _ in range(8):
                first, second = chance.sample([*tasks, *tops], 2)
                Relation.objects.get_or_create(
                    kind="follows", first=first, second=second,
                    defaults={"gap": chance.choice([0, 0, 1, 3])},
                )  # fmt: skip
                try:
                    Network().settle()
                except Exception:
                    Relation.objects.filter(first=first, second=second).delete()
            net = Network()
            net.settle(plan=hall.pk)
            net.settle(plan=roof.pk)
            net.settle()
            self.assertEqual(deepcopy(net).settle(), set())  # planned again, it stays like this
            end, found = end_of(net, hall.pk), slack_in(net, hall.pk)
            for number, slack in found.items():
                tried = 0
                while tried < 60:
                    later = deepcopy(net)
                    later.shift(number, tried + 1)
                    later.settle()
                    if end_of(later, hall.pk) > end:
                        break
                    tried += 1
                self.assertEqual(slack, tried, (number, end))


class PlanAgainTest(TimelineTest):
    def test_new_holiday(self):
        a, b, c = self.task(3, 7), self.task(10, 11), self.task(27, 28)
        done, half = self.task(5, 6), self.task(first=6)
        self.follow(b, a)
        self.change(done, status="done")
        self.assertEqual(self.plan_rows(), {})
        self.holiday(5, 6)
        self.assertEqual([self.days(t) for t in (a, b)], [(3, 7), (10, 11)])
        wanted = {a.pk: (3, 7, 3, 11), b.pk: (10, 11, 12, 13), half.pk: (6, None, 7, None)}
        self.assertEqual(self.plan_rows(), wanted)
        self.assertEqual([self.days(t) for t in (a, b)], [(3, 7), (10, 11)])
        self.assertEqual(self.confirm().status_code, 302)
        self.assertEqual([self.days(t) for t in (a, b, c)], [(3, 11), (12, 13), (27, 28)])
        self.assertEqual((self.days(done), self.length(a)), ((5, 6), 5))
        self.assertEqual(Task.objects.get(pk=a.pk).changes.first().user, self.user("wim"))
        self.assertEqual(self.plan_rows(), {})
        # Without the holidays nothing gets earlier, only the length is right again.
        Holiday.objects.all().delete()
        self.assertEqual(self.plan_rows(), {a.pk: (3, 11, 3, 7)})

    def test_other_days_of_the_week(self):
        task = self.task(6, 11)  # 4 working days
        Project.objects.update(works_on="123456")
        self.assertEqual(self.plan_rows(), {task.pk: (6, 11, 6, 10)})
        Project.objects.update(works_on="1")
        self.assertEqual(self.plan_rows(), {task.pk: (6, 11, 10, 31)})

    def test_subtasks_move_one_by_one_and_followers_everywhere(self):
        a, top = self.task(3, 4), self.task()
        x, y = self.task(5, 5, parent=top.pk), self.task(12, 12, parent=top.pk)
        other = self.task(5, 5, project="ROOF")
        self.follow(top, a)
        self.follow(other, a)
        self.holiday(4)
        wanted = {a.pk: (3, 4, 3, 5), x.pk: (5, 5, 6, 6), other.pk: (5, 5, 6, 6)}
        wanted[top.pk] = (5, 12, 6, 12)
        self.assertEqual(self.plan_rows(), wanted)
        page = self.page("/p/HALL/plan-again", self.wim)
        self.assertIn("from its subtasks", page)
        self.join(self.hall, "guest", "worker")
        self.assertNotIn(other.pk, self.plan_rows(self.guest))
        self.assertIn(
            "1 task in projects that you can", self.page("/p/HALL/plan-again", self.guest)
        )
        self.confirm()
        self.assertEqual([self.days(t) for t in (x, y, other)], [(6, 6), (12, 12), (6, 6)])

    def test_only_what_was_seen(self):
        self.task(3, 7)
        self.holiday(5)
        page = self.page("/p/HALL/plan-again")
        mark = re.search(r'name="fingerprint" value="(\w+)"', page)[1]
        late = self.task(3, 4)
        self.holiday(4)
        answer = self.wim.post("/p/HALL/plan-again", {"fingerprint": mark})
        self.refuse(answer, "look at it again", status=409)
        self.assertEqual(self.days(late), (3, 4))
        self.assertEqual(self.rita.get("/p/HALL/plan-again").status_code, 403)
        self.assertEqual(self.rita.post("/p/HALL/plan-again").status_code, 403)

    def test_fixed_days_stay(self):
        Fixed.objects.create(type=TaskType.objects.first(), status_id=Status.WAITING, builtin="due")
        a, b = self.task(3, 7), self.task(17, 18)
        for task in (a, b):
            self.change(task, status="waiting")
        self.holiday(5)
        self.assertEqual(self.plan_rows(), {})
        self.assertIn("days are fixed", self.page("/p/HALL/plan-again"))
        c = self.task(6, 14)
        self.follow(b, c)
        self.holiday(12, 13, 14, 17)
        self.refuse(self.wim.get("/p/HALL/plan-again"), "fixed in its present status")


class SavedPlanTest(TimelineTest):
    def test_compare(self):
        same, late, early = self.task(3, 4), self.task(3, 7), self.task(10, 14)
        gone, off, bare = self.task(3, 4, title="Gone"), self.task(3, 4), self.task()
        before = self.task(3, 4)
        self.change(before, status="cancelled")
        answer = self.wim.post("/p/HALL/plans", {"plan_name": "Contract"})
        self.assertRedirects(answer, "/p/HALL/timeline")
        self.refuse(self.wim.post("/p/HALL/plans", {"plan_name": "contract"}), "already")
        self.refuse(self.wim.post("/p/HALL/plans", {"plan_name": " "}), "name")
        self.assertEqual(self.rita.post("/p/HALL/plans", {"plan_name": "x"}).status_code, 403)
        self.change(late, due=day(11))
        self.change(early, start=day(6), due=day(7))
        self.change(off, status="cancelled")
        self.admin.post(f"/t/{gone.pk}/delete")
        new = self.task(5, 6)
        self.wim.post("/p/HALL/plans", {"plan_name": "Second"})
        page = self.page()
        self.assertEqual(len(self.on_page("/p/HALL/timeline", "plan-row")), 2)
        addresses = re.findall(r'data-testid="compare" href="([^"]+)"', page)
        rows = re.findall(
            r'data-testid="compare-row" data-task="(\d+)">.*?'
            r'data-testid="(slipped|new|dropped)"[^>]*>([^<]*)<',
            self.page(addresses[0], self.rita),
            re.DOTALL,
        )
        wanted = {same: "0", late: "2", early: "-5", off: "dropped", bare: "–", new: "new"}
        wanted = {str(task.pk): text for task, text in wanted.items()} | {str(gone.pk): "dropped"}
        self.assertEqual({pk: unescape(text) for pk, _, text in rows}, wanted)
        self.assertIn("Gone", self.page(addresses[0]))
        self.assertIn("3 working days earlier", self.page(addresses[0]))
        self.assertEqual(self.wim.get(addresses[0].replace("HALL", "ROOF")).status_code, 404)
