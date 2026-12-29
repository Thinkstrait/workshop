"""Planned and possible hours, the warning, and who can do a task"""

import re
from datetime import date
from unittest.mock import patch

from absences.models import Absence, State, Why
from hours.models import Entry, WeekHours, WorkKind
from people.models import Team
from projects.models import Holiday, Project
from tasks.models import Task

from .test_rules import RuleTest

MONDAY = date(2027, 5, 10)


class LoadTest(RuleTest):
    def setUp(self):
        super().setUp()
        Project.objects.update(works_on="12345")
        self.on(MONDAY)
        for name in ("wim", "guest"):
            self.week_hours(name, 40)
        self.join(self.hall, "guest", "worker")

    def on(self, day):
        clock = patch("django.utils.timezone.localdate", lambda *args: day)
        clock.start()
        self.addCleanup(clock.stop)

    def week_hours(self, name, hours, valid_from="2027-01-01"):
        WeekHours.objects.create(user=self.user(name), minutes=hours * 60, valid_from=valid_from)

    def work(self, start, due, estimate, name="wim", **more):
        task = self.new_task(
            start=start, due=due, estimate=estimate, assignee=self.user(name).pk, **more
        )
        self.wim.get("/projects")  # shows the messages, so that they don't come up later
        return task

    def be_away(self, name, first, last, half=False, state=State.COUNTS, why=Why.SICK):
        Absence.objects.create(
            user=self.user(name), first=first, last=last, half=half, state=state, why=why
        )

    def cells(self, name="wim", client=None, query=""):
        """{Monday: (planned, possible, percent, overload)}"""
        page = (client or self.wim).get(f"/workload{query}").content.decode()
        rows = re.findall(r'data-testid="person-row">(.*?)</tr>', page, re.DOTALL)
        for row in rows:
            if re.search(rf"<th>{name}\b", row):
                cells = re.findall(r'data-week="(.*?)"(.*?)</td>', row, re.DOTALL)
                return {
                    week: (
                        *(
                            re.search(rf'data-testid="{what}"[^>]*>(.*?)<', cell)[1]
                            for what in ("planned", "possible", "percent")
                        ),
                        'data-testid="overload"' in cell,
                    )
                    for week, cell in cells
                }
        return None

    def shares(self, client, week, name="wim"):
        page = client.get(f"/workload/{self.user(name).pk}/{week}").content.decode()
        rows = re.findall(r'data-testid="share-row">(.*?)</tr>', page, re.DOTALL)
        return [
            (
                re.sub(r"<[^>]*>", "", row.split("</td>")[0]).strip().rsplit(" (")[0],
                re.search(r'data-testid="share">(.*?)<', row)[1],
            )
            for row in rows
        ]


class WorkloadTest(LoadTest):
    def test_twelve_weeks(self):
        cells = self.cells()
        self.assertEqual(len(cells), 12)
        self.assertEqual((min(cells), max(cells)), ("2027-05-10", "2027-07-26"))
        self.assertEqual(cells["2027-05-10"], ("0:00", "40:00", "0 %", False))

    def test_spread_evenly_over_working_days(self):
        self.work("2027-05-13", "2027-05-18", "20", title="Wall")  # Thu, Fri, Mon, Tue
        cells = self.cells()
        self.assertEqual(cells["2027-05-10"], ("10:00", "40:00", "25 %", False))
        self.assertEqual(cells["2027-05-17"], ("10:00", "40:00", "25 %", False))
        self.assertEqual(self.shares(self.wim, "2027-05-17"), [("Wall", "10:00")])

    def test_what_is_left_from_today_on(self):
        task = self.work("2027-05-03", "2027-05-21", "30")
        self.use(task, "wim", 300)
        self.use(task, "guest", 300)
        self.assertEqual(self.cells()["2027-05-10"][0], "10:00")  # 20 h on 10 days
        self.assertEqual(self.cells()["2027-05-17"][0], "10:00")
        self.on(date(2027, 5, 19))  # a Wednesday: three days are left
        self.assertEqual(self.cells()["2027-05-17"][0], "20:00")
        self.use(task, "wim", 1200)
        self.assertEqual(self.cells()["2027-05-17"][0], "0:00")

    def use(self, task, name, minutes):
        kind = WorkKind.objects.first()
        Entry.objects.create(
            task=task, user=self.user(name), day="2027-05-03", minutes=minutes, kind=kind
        )

    def test_late_is_all_on_today(self):
        self.work("2027-04-01", "2027-04-20", "50")
        cells = self.cells()
        self.assertEqual(cells["2027-05-10"], ("50:00", "40:00", "125 %", True))
        self.assertEqual(cells["2027-05-17"][0], "0:00")

    def test_free_days_and_absences(self):
        Holiday.objects.create(day="2027-05-17", name="Whit Monday")
        self.be_away("wim", "2027-05-18", "2027-05-18")
        self.be_away("wim", "2027-05-19", "2027-05-23", half=True)
        self.be_away("wim", "2027-05-24", "2027-05-28", state=State.WAITING, why=Why.HOLIDAY)
        cells = self.cells()
        self.assertEqual(cells["2027-05-17"][1], "12:00")
        self.assertEqual(cells["2027-05-24"][1], "40:00")  # not approved
        self.work("2027-05-17", "2027-05-18", "12")  # one working day
        self.assertEqual(self.cells()["2027-05-17"], ("12:00", "12:00", "100 %", False))

    def test_weekly_hours_change(self):
        self.week_hours("wim", 20, "2027-05-19")
        self.assertEqual(self.cells()["2027-05-17"][1], "28:00")
        self.assertEqual(self.cells()["2027-05-24"][1], "20:00")

    def test_little_more_than_all_is_too_much(self):
        self.work("2027-05-10", "2027-05-14", "40.02")
        self.assertEqual(self.cells()["2027-05-10"][2:], ("101 %", True))
        self.work("2027-05-17", "2027-05-21", "39.98")
        self.assertEqual(self.cells()["2027-05-17"][2:], ("99 %", False))

    def test_somebody_without_hours_or_away(self):
        self.join(self.hall, "rita", "worker")
        self.work("2027-05-10", "2027-05-14", "10", "rita")
        self.assertEqual(self.cells("rita")["2027-05-10"], ("10:00", "0:00", "–", False))
        self.be_away("wim", "2027-05-10", "2027-05-14")
        self.work("2027-05-10", "2027-05-14", "10")
        self.assertEqual(self.cells()["2027-05-10"], ("10:00", "0:00", "–", True))

    def test_closed_tasks_and_parents_do_not_count(self):
        done = self.work("2027-05-10", "2027-05-14", "10")
        self.save(
            self.wim, done, start="2027-05-10", due="2027-05-14", estimate="10", status="done"
        )
        parent = self.work("2027-05-10", "2027-05-14", "10")
        self.work("2027-05-10", "2027-05-14", "6", "guest", parent=parent.pk)
        self.assertEqual(self.cells()["2027-05-10"][0], "0:00")
        self.assertEqual(self.cells("guest")["2027-05-10"][0], "6:00")

    def test_other_work_stays_hidden(self):
        self.work("2027-05-10", "2027-05-14", "10", title="Secret beam", project="ROOF")
        self.work("2027-05-10", "", "10", title="Secret nail", project="ROOF")
        self.assertEqual(self.cells(client=self.guest)["2027-05-10"][0], "10:00")
        self.assertEqual(self.shares(self.guest, "2027-05-10"), [("other work", "10:00")])
        self.assertEqual(self.shares(self.wim, "2027-05-10"), [("Secret beam", "10:00")])
        for address in ("/workload", f"/workload/{self.user('wim').pk}/2027-05-10"):
            self.assertNotContains(self.guest.get(address), "Secret")
        self.assertContains(self.guest.get("/workload"), 'data-testid="unplanned-row"')
        self.assertContains(self.wim.get("/workload"), "Secret nail")

    def test_filter_by_team(self):
        team = Team.objects.create(name="masons", lead=self.user("wim"))
        team.people.add(self.user("wim"))
        self.assertIsNone(self.cells("guest", query=f"?team={team.pk}"))
        self.assertIsNotNone(self.cells("wim", query=f"?team={team.pk}"))
        self.assertIsNotNone(self.cells("guest", query="?team="))
        self.assertEqual(self.wim.get("/workload?team=999").status_code, 422)

    def test_wrong_weeks(self):
        for week in ("2027-05-11", "nonsense", "9999-12-31"):
            answer = self.wim.get(f"/workload/{self.user('wim').pk}/{week}")
            self.assertEqual(answer.status_code, 404)


class WarningTest(LoadTest):
    def warning(self, answer, client=None):
        self.assertEqual(answer.status_code, 302, self.error(answer))
        page = (client or self.wim).get(answer.url).content.decode()
        return " ".join(re.findall(r'data-testid="warning">(.*?)</p>', page))

    def fields(self, task):
        return {"start": task.start or "", "due": task.due or "", "estimate": task.estimate or ""}

    def test_away_the_whole_time(self):
        self.be_away("wim", "2027-05-17", "2027-05-21")
        entries = {"title": "x", "type": "Task", "priority": "normal", "estimate": "4"}
        entries |= {"assignee": self.user("wim").pk, "start": "2027-05-19", "due": "2027-05-21"}
        text = self.warning(self.wim.post("/p/HALL/new-task", entries))
        self.assertIn("wim is away the whole time (2027-05-19 to 2027-05-21)", text)
        task = Task.objects.latest("pk")
        self.assertEqual(task.assignee, self.user("wim"))  # saved all the same
        text = self.warning(self.save(self.wim, task, **self.fields(task) | {"due": "2027-05-24"}))
        self.assertNotIn("away", text)

    def test_too_much_in_one_week(self):
        self.work("2027-05-17", "2027-05-21", "30")
        task = self.new_task(start="2027-05-20", due="2027-05-25", estimate="20")
        answer = self.save(self.wim, task, **self.fields(task), assignee=self.user("wim").pk)
        self.assertEqual(self.warning(answer), "")  # exactly 40 hours in that week
        task.refresh_from_db()
        text = self.warning(self.save(self.wim, task, **self.fields(task) | {"estimate": "21"}))
        self.assertIn("more than 100 percent", text)
        self.assertIn("2027-05-17 (40:30 of 40:00 hours)", text)
        self.assertNotIn("2027-05-24", text)
        task.refresh_from_db()
        text = self.warning(self.save(self.wim, task, **self.fields(task), priority="high"))
        self.assertEqual(text, "")  # nothing about the person or the days was changed

    def test_only_weeks_of_the_task(self):
        self.work("2027-05-10", "2027-05-14", "80")
        task = self.new_task(start="2027-05-17", due="2027-05-21", estimate="10")
        answer = self.save(self.wim, task, **self.fields(task), assignee=self.user("wim").pk)
        self.assertEqual(self.warning(answer), "")


class WhoTest(LoadTest):
    def rows(self, task, client=None):
        page = (client or self.wim).get(f"/t/{task.pk}/who").content.decode()
        rows = re.findall(r'data-testid="person-row">(.*?)</tr>', page, re.DOTALL)
        return [
            (
                re.search(r'class="main">(.*?)<', row)[1],
                re.search(r'data-testid="free">(.*?)<', row)[1],
            )
            for row in rows
        ]

    def test_the_most_room_first(self):
        task = self.work("2027-05-13", "2027-05-18", "20")
        rows = [("guest", "32:00"), ("wim", "32:00"), ("rita", "0:00")]
        self.assertEqual(self.rows(task), rows)  # without the task itself
        self.work("2027-05-10", "2027-05-14", "10", "guest")
        rows = [("wim", "32:00"), ("guest", "28:00"), ("rita", "0:00")]
        self.assertEqual(self.rows(task), rows)
        self.be_away("wim", "2027-05-17", "2027-05-18")
        self.assertEqual(self.rows(task)[:2], [("guest", "28:00"), ("wim", "16:00")])
        self.assertContains(self.wim.get(f"/t/{task.pk}"), 'data-testid="who"')

    def test_it_needs_days_and_an_estimate(self):
        task = self.new_task(start="2027-05-13")
        self.assertNotContains(self.wim.get(f"/t/{task.pk}"), 'data-testid="who"')
        self.assertContains(self.wim.get(f"/t/{task.pk}/who"), "last day, estimate")

    def test_giving_it_from_the_list(self):
        task = self.new_task(start="2027-05-13", due="2027-05-18", estimate="90")
        address = f"/t/{task.pk}/give/{self.user('guest').pk}"
        self.assertEqual(self.rita.post(address).status_code, 403)
        answer = self.wim.post(address, {"version": task.version})
        self.assertContains(self.wim.get(answer.url), 'data-testid="warning"')
        task.refresh_from_db()
        self.assertEqual(task.assignee, self.user("guest"))
