"""Status reports and the page of the board. Run: ./test.sh tests.test_reports"""

import re
from datetime import UTC, datetime
from unittest.mock import patch

from projects.models import Project
from reports.models import Report
from tasks.models import Milestone

from .test_structure import StructureTest, day

GREEN = {"time": "green", "money": "green", "quality": "green"}


class ReportTest(StructureTest):
    """mara manages the hall, wim works there, rita reads, guest is nothing. Today is 2027-05-14."""

    now = datetime(2027, 5, 14, 12, tzinfo=UTC)

    def setUp(self):
        patched = patch("django.utils.timezone.now", lambda: self.now)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()
        self.mara = self.sign_up("mara")
        self.join(self.hall, "mara", "manager")

    def later(self, *day):
        self.now = datetime(*day, 12, tzinfo=UTC)
        for name in ("admin", "wim", "rita", "guest", "mara"):
            getattr(self, name).force_login(self.user(name))

    def write(self, client=None, project="HALL", expected=302, **values):
        answer = (client or self.mara).post(f"/p/{project}/reports/new", GREEN | values)
        self.assertEqual(answer.status_code, expected, self.error(answer))
        return answer if expected != 302 else Report.objects.latest("pk")

    def published(self, client=None, project="HALL", **values):
        return self.write(client, project, publish="1", **values)

    def shows(self, report, name, client=None):
        found = self.on_page(f"/p/{report.project.key}/reports/{report.pk}", name, client)
        return found[0] if found else None

    def suggested(self, project="HALL", client=None):
        address = f"/p/{project}/reports/new"
        return [
            self.on_page(address, f"suggested-{name}", client or self.mara)[0]
            for name in ("time", "money")
        ]

    def milestone(self, number, name="Shell", project=None):
        return Milestone.objects.create(project=project or self.hall, name=name, day=day(number))

    def money(self, budget, cost):
        if budget:
            self.mara.post(
                "/p/HALL/budget", {"name": "a", "budget_kind": "material", "amount": budget}
            )
        entries = {
            "day": day(1), "text": "Oak", "cost_kind": "material", "amount": "1", "unit": "",
            "price": cost, "task_number": "",
        }  # fmt: skip
        answer = self.mara.post("/p/HALL/costs", entries)
        self.assertEqual(answer.status_code, 302, self.error(answer))


class WritingTest(ReportTest):
    def test_figures_stay(self):
        self.milestone(30)
        self.milestone(20, "Roof on")
        top = self.new_task()
        self.new_task(parent=top.pk, estimate="3", percent="50", due=day(13))
        part = self.new_task(parent=top.pk, estimate="1", percent="10")
        self.new_task(estimate="4", status="done")
        self.new_task(status="cancelled", estimate="2")
        self.wim.post(f"/t/{part.pk}/hours", {"day": day(1), "time": "1:30", "work_kind": 1})
        self.money("100", "40")
        report = self.write(time="yellow", text="All well")
        expected = {
            # (3 * 50 + 10) / 4 = 40; (4 * 40 + 4 * 100) / 8
            "progress": "70 %", "open-tasks": "3", "late-tasks": "2", "finished-tasks": "1",
            "hours-used": "1:30", "hours-estimated": "10:00", "next-milestone": "Roof on, 2027-05-20",
            "budget": "100.00", "forecast": "40.00", "state": "draft",
        }  # fmt: skip
        self.assertEqual({name: self.shows(report, name, self.mara) for name in expected}, expected)
        self.change(part, status="done")
        self.money("", "500")
        Milestone.objects.all().delete()
        self.mara.post(
            f"/p/HALL/reports/{report.pk}",
            GREEN | {"time": "yellow", "version": 1, "text": "x", "publish": "1"},
        )
        expected |= {"state": "published", "text": "x", "time": "yellow"}
        self.assertEqual({name: self.shows(report, name, self.mara) for name in expected}, expected)
        self.assertEqual(self.shows(report, "progress", self.guest), "70 %")
        for name in ("budget", "forecast", "suggested-money", "suggested-time"):
            self.assertIsNone(self.shows(report, name, self.wim), name)

    def test_suggested(self):
        self.assertEqual(self.suggested(), ["green", "green"])
        self.money("", "500")
        self.assertEqual(self.suggested()[1], "green")  # no budget
        self.money("555.56", "0")
        self.assertEqual(self.suggested()[1], "green")
        self.money("", "0.01")
        self.assertEqual(self.suggested()[1], "yellow")  # 500.01 of 555.56 is just 90 percent
        self.money("", "55.55")
        self.assertEqual(self.suggested()[1], "yellow")
        self.money("", "0.01")
        self.assertEqual(self.suggested()[1], "red")
        late = self.new_task(due=day(13))
        self.assertEqual(self.suggested()[0], "yellow")
        self.change(late, status="cancelled")
        self.assertEqual(self.suggested()[0], "green")
        shell = self.milestone(14)
        slips = self.new_task(milestone=shell.pk, due=day(14))
        self.assertEqual(self.suggested()[0], "green")
        type(slips).objects.filter(pk=slips.pk).update(due=day(20))
        self.assertEqual(self.suggested()[0], "yellow")
        Milestone.objects.update(day=day(13))
        self.assertEqual(self.suggested()[0], "red")
        Milestone.objects.update(closed_at=self.now)
        self.assertEqual(self.suggested()[0], "green")

    def test_a_better_colour_needs_a_reason(self):
        self.new_task(due=day(13))
        self.refuse(self.write(expected=422), "Please say why")
        self.refuse(self.write(expected=422, why_better="  "), "Please say why")
        self.assertFalse(Report.objects.exists())
        self.write(time="yellow")
        self.write(time="red")
        report = self.published(why_better="Rain")
        self.assertEqual(self.shows(report, "why-better", self.rita), "Rain")
        self.refuse(self.write(time="blue", expected=422), "Time")

    def test_who_and_until_when(self):
        for client in (self.wim, self.rita, self.guest):
            self.assertEqual(client.get("/p/HALL/reports/new").status_code, 403)
            self.write(client, expected=403)
            self.assertEqual(self.on_page("/p/HALL/reports", "new-report", client), [])
        report = self.write()
        address = f"/p/HALL/reports/{report.pk}"
        self.assertEqual(self.on_page("/p/HALL/reports", "state", self.mara), ["draft"])
        self.assertEqual(self.on_page("/p/HALL/reports", "report-row"), [])
        self.assertEqual(self.wim.get(address).status_code, 404)
        self.assertEqual(self.wim.post(address, GREEN | {"version": 1}).status_code, 404)
        changed = GREEN | {"version": 1, "quality": "red"}
        self.assertRedirects(self.admin.post(address, changed), address)
        self.refuse(self.mara.post(address, changed), "changed since", status=409)
        self.mara.post(address, changed | {"version": 2, "publish": "1"})
        self.assertEqual(self.on_page("/p/HALL/reports", "state"), ["published"])
        for entries in (changed | {"version": 2}, changed | {"version": 3, "quality": "green"}):
            self.refuse(self.mara.post(address, entries), "published")
        self.refuse(self.mara.post(address + "/delete"), "published")
        self.now = datetime(2027, 5, 14, 13, tzinfo=UTC)
        self.mara.post(address + "/new-figures")
        report.refresh_from_db()
        self.assertEqual((report.quality, report.version, report.figures_at.hour), ("red", 3, 12))
        self.assertEqual(self.on_page(address, "save", self.mara), [])

    def test_a_draft_gets_new_figures_and_can_be_deleted(self):
        report = self.write()
        self.new_task()
        self.assertEqual(self.shows(report, "open-tasks", self.mara), "0")
        self.mara.post(f"/p/HALL/reports/{report.pk}/new-figures")
        self.assertEqual(self.shows(report, "open-tasks", self.mara), "1")
        self.mara.post(f"/p/HALL/reports/{report.pk}/delete")
        self.assertFalse(Report.objects.exists())

    def test_hidden_and_archived(self):
        self.published(self.admin, "ROOF")
        self.assertEqual(self.guest.get("/p/ROOF/reports").status_code, 404)
        Project.objects.filter(key="ROOF").update(archived_at=self.now)
        self.assertEqual(self.on_page("/p/ROOF/reports", "state"), ["published"])
        self.write(self.admin, "ROOF", expected=403)


class PortfolioTest(ReportTest):
    def rows(self, client=None, **query):
        """[(key, {testid: text})]"""
        page = (client or self.admin).get("/portfolio", query).content.decode()
        found = []
        for row in re.findall(r'<tr data-testid="project-row".*?</tr>', page, re.DOTALL):
            parts = re.findall(r'<(\w+)[^>]*data-testid="([\w-]+)"[^>]*>(.*?)</\1>', row)
            found.append(
                (
                    re.search('data-key="([^"]*)"', row)[1],
                    {b: re.sub("<[^>]+>", "", c) for _, b, c in parts if b != "stars"},
                )
            )
        return found

    def test_colours_and_trends(self):
        self.new_task(percent="30")
        self.assertEqual(
            self.rows(self.guest), [("HALL", {"progress": "30 %", "next-milestone": "–"})]
        )
        self.published(time="red", quality="yellow")
        self.write(time="green")
        self.assertEqual(
            self.rows(self.guest)[0][1],
            {"time": "red", "money": "green", "quality": "yellow", "progress": "30 %",
             "next-milestone": "–", "age": "0"},
        )  # fmt: skip
        self.later(2027, 6, 18)
        self.assertNotIn("old", self.rows()[0][1])
        self.assertEqual(self.rows()[0][1]["age"], "35")
        self.later(2027, 6, 19)
        self.assertEqual((self.rows()[0][1]["age"], self.rows()[0][1]["old"]), ("36", "old"))
        self.published(time="yellow", quality="red")
        self.milestone(20)
        now = self.rows(self.guest)[0][1]
        self.assertEqual(
            [now[f"{n}-trend"] for n in ("time", "money", "quality")], ["better", "same", "worse"]
        )
        self.assertEqual((now["age"], now["next-milestone"]), ("0", "Shell, 2027-05-20"))
        self.assertNotIn("old", now)

    def test_the_worst_first(self):
        for key, name in (("A", "Alpha"), ("B", "Beta"), ("C", "Gamma"), ("D", "Delta")):
            Project.objects.create(key=key, name=name)
        self.published(self.admin, "A", quality="yellow", time="yellow", money="yellow")
        self.published(self.admin, "C", quality="red")
        self.published(self.admin, "HALL")
        self.published(self.admin, "ROOF", quality="red", time="yellow")
        keys = lambda **query: [key for key, _ in self.rows(**query)]
        self.assertEqual(keys(), ["A", "B", "D", "C", "HALL", "ROOF"])
        self.assertEqual(keys(worst=1), ["HALL", "ROOF", "C", "A", "B", "D"])
        self.assertEqual([key for key, _ in self.rows(self.guest)], ["HALL"])
