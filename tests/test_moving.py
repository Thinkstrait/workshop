"""Moving a task to another project"""

import re
from datetime import date
from html import unescape

from custom.models import Field
from inbox.models import Message
from money.models import Cost
from projects.models import Project
from tasks.models import Milestone, Stretch, Task

from .test_money import MoneyTest
from .test_structure import StructureTest


class MovingTest(StructureTest):
    def setUp(self):
        super().setUp()
        Project.objects.update(works_on="12345")
        self.join(self.hall, "wim", "manager")
        self.join(self.roof, "wim", "manager")

    def plan(self, task, to="ROOF", client=None, status=200):
        answer = (client or self.wim).post(f"/t/{task.pk}/move", {"move_project": to})
        self.assertEqual(answer.status_code, status, self.error(answer))
        return answer

    def lost(self, answer):
        rows = re.findall(r'data-testid="lost-row">(.*?)</tr>', answer.content.decode(), re.DOTALL)
        return [" ".join(unescape(re.sub("<[^>]+>", " ", row)).split()) for row in rows]

    def confirm(self, answer, task, status=302):
        fields = dict(
            re.findall(r'name="(move_project|seen)" value="([^"]*)"', answer.content.decode())
        )
        self.assertIn('data-testid="confirm"', answer.content.decode())
        answer = self.wim.post(f"/t/{task.pk}/move", fields)
        self.assertEqual(answer.status_code, status, self.error(answer))
        return answer

    def test_everything_stays(self):
        top = self.new_task(title="Top")
        low = self.new_task(title="Low", parent=top.pk, start="2027-05-03", due="2027-05-10")
        other = self.new_task(title="Other")
        self.linked(low, "blocked by", other)
        self.wim.post(f"/t/{low.pk}/comments", {"comment": "See [[Plaster]]"})
        self.wim.post(f"/t/{low.pk}/checks", {"check_text": "Ladder"})
        self.wim.post(f"/t/{low.pk}/hours", {"day": "2026-01-05", "time": "1", "work_kind": 1})
        Project.objects.filter(key="ROOF").update(works_on="123")
        page = self.plan(top)
        self.assertEqual(self.lost(page), [])
        self.assertEqual(Task.objects.get(pk=top.pk).project, self.hall)
        self.assertRedirects(self.confirm(page, top), f"/t/{top.pk}")
        top, low = Task.objects.get(pk=top.pk), Task.objects.get(pk=low.pk)
        self.assertEqual((top.project, low.project, low.parent), (self.roof, self.roof, top))
        self.assertEqual((str(low.due), low.length), ("2027-05-10", 4))
        self.assertEqual(
            (low.comments.count(), low.checklist.count(), low.hours.count()), (1, 1, 1)
        )
        self.assertEqual(low.relations_in.count(), 1)
        change = low.changes.first()
        self.assertEqual(
            (change.label, change.old, change.new), ("Project", "Town hall (HALL)", "Roof (ROOF)")
        )
        self.assertIn(f"/t/{low.pk}", self.wim.get("/p/ROOF/wiki-lists").content.decode())
        self.assertNotIn("Plaster", self.wim.get("/p/HALL/wiki-lists").content.decode())
        self.assertEqual(self.guest.get(f"/t/{low.pk}").status_code, 404)

    def test_what_gets_lost(self):
        own = Field.objects.create(name="Colour", kind="text")
        own.projects.add(self.hall)
        everywhere = Field.objects.create(name="Size", kind="text")
        milestone = Milestone.objects.create(project=self.hall, name="Shell", day=date(2027, 6, 1))
        stretch = Stretch.objects.create(
            project=self.hall, name="May", first=date(2027, 5, 1), last=date(2027, 5, 31)
        )
        self.join(self.hall, "rita", "worker")
        self.join(self.roof, "rita", "reader")
        above = self.new_task(title="Above")
        task = self.new_task(
            title="Gutter", parent=above.pk, milestone=milestone.pk, stretch=stretch.name,
            assignee=self.user("rita").pk, **{own.key: "red", everywhere.key: "big"},
        )  # fmt: skip
        cost = Cost.objects.create(project=self.hall, task=task, day=date(2027, 5, 3), text="Wood",
                                   kind="material", amount=1, price=100, unit="m")  # fmt: skip
        page = self.plan(task)
        rows = self.lost(page)
        self.assertEqual(len(rows), 6, rows)
        for word in ("Above", "Shell", "May", "rita", "Colour: red", "Wood"):
            self.assertTrue(any(word in row for row in rows), word)
        Message.objects.all().delete()
        self.confirm(page, task)
        task = Task.objects.get(pk=task.pk)
        self.assertEqual((task.parent, task.milestone, task.stretch, task.given_to), (None,) * 4)
        self.assertEqual([value.field for value in task.values.exclude(raw="")], [everywhere])
        cost.refresh_from_db()
        self.assertEqual((cost.task, cost.project), (None, self.hall))
        labels = {change.label: change.old for change in task.changes.all()}
        self.assertEqual((labels["Milestone"], labels["Colour"]), ("Shell", "red"))
        self.assertIn("Colour", self.wim.get(f"/t/{task.pk}").content.decode())  # in the history

    def test_a_milestone_of_the_project_around_stays(self):
        milestone = Milestone.objects.create(
            project=self.hall, name="All", day=date(2027, 6, 1), for_inside=True
        )
        task = self.new_task(milestone=milestone.pk)
        page = self.plan(task)
        self.assertEqual(self.lost(page), [])
        self.confirm(page, task)
        self.assertEqual(Task.objects.get(pk=task.pk).milestone, milestone)
        self.assertEqual(len(self.lost(self.plan(task, "HALL"))), 0)

    def test_changed_meanwhile(self):
        task = self.new_task(title="Gutter")
        page = self.plan(task)
        self.change(task, assignee=self.user("wim").pk)
        page = self.confirm(page, task, status=409)
        self.assertIn("read again", self.error(page))
        self.assertEqual(Task.objects.get(pk=task.pk).project, self.hall)
        self.confirm(page, task)
        self.assertEqual(Task.objects.get(pk=task.pk).project, self.roof)

    def test_who_and_where(self):
        task = self.new_task()
        self.assertEqual(self.wim.get(f"/t/{task.pk}/move").status_code, 302)
        self.assertIn('value="ROOF"', self.wim.get(f"/t/{task.pk}").content.decode())
        self.assertIn("Choose the project", self.error(self.plan(task, "HALL", status=422)))
        self.join(self.roof, "wim", "worker")
        self.assertIn("Choose the project", self.error(self.plan(task, status=422)))
        self.assertNotIn("move-task", self.wim.get(f"/t/{task.pk}").content.decode())
        self.join(self.hall, "wim", "worker")
        self.join(self.roof, "wim", "manager")
        self.plan(task, status=403)
        for fields in (
            {"is_template": True},
            {"is_template": False, "archived_at": "2027-01-01T00:00Z"},
        ):
            Project.objects.filter(key="ROOF").update(**fields)
            self.plan(task, client=self.admin, status=422)

    def test_a_closed_milestone(self):
        milestone = Milestone.objects.create(project=self.hall, name="Shell", day=date(2027, 6, 1))
        task = self.new_task(milestone=milestone.pk)
        Milestone.objects.update(closed_at="2027-01-01T00:00Z")
        self.assertIn("is closed", self.error(self.plan(task, status=422)))


class InvoiceTest(MoneyTest):
    def test_hours_on_an_invoice(self):
        self.join(self.roof, "guest", "manager")
        top = self.new_task(title="Top")
        task = self.new_task(title="Low", parent=top.pk)
        self.rate("wim", "50")
        self.entered(task)
        invoice = self.issue()
        answer = self.guest.post(f"/t/{top.pk}/move", {"move_project": "ROOF"})
        self.assertRefused(answer, "on an invoice", 422)
        self.cancel(invoice)
        self.assertEqual(
            self.guest.post(f"/t/{top.pk}/move", {"move_project": "ROOF"}).status_code, 200
        )
