"""Tables of tasks, saved ones, and sending them. Run: ./test.sh tests.test_tables"""

import csv
import io
import re
from datetime import UTC, date, datetime
from html import unescape
from unittest.mock import patch
from urllib.parse import urlencode

import inbox.daily
import tables.sending
from inbox.models import Message
from projects.models import Project
from tables.models import SavedTable
from tasks.models import Milestone

from .test_custom import CustomTest


class TableTest(CustomTest):
    now = datetime(2027, 5, 14, 12, tzinfo=UTC)  # a Friday

    def setUp(self):
        patched = patch("django.utils.timezone.now", lambda: self.now)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()

    def read(self, page):
        """{(row, column): text}; the sums have None as the row or the column"""
        found = {}
        for tag, testid, more, text in re.findall(
            r'<(\w+)[^>]*data-testid="(sum-(?:cell|row|across|all))"([^>]*)>(.*?)</\1>', page
        ):
            row, across = (re.search(f'data-{n}="([^"]*)"', more) for n in ("row", "across"))
            text = re.sub("<[^>]+>", "", text)
            found[row and unescape(row[1]), across and unescape(across[1])] = text
        return found

    def cells(self, rows, across, client=None, expected=200, **query):
        query = {"rows": rows, "across": across} | query
        answer = (client or self.wim).get(f"/table?{urlencode(query)}")
        self.assertEqual(answer.status_code, expected, self.error(answer))
        self.page = answer.content.decode()
        return self.read(self.page)

    def click(self, row, across, client=None):
        """The numbers of the tasks behind a cell"""
        cell = re.search(
            rf'data-testid="sum-cell" data-row="{row}" data-across="{across}"[^>]*><a href="([^"]*)"',
            self.page,
        )
        page = (client or self.wim).get(unescape(cell[1])).content.decode()
        return [int(n) for n in re.findall(r'data-testid="number">(\d+)<', page)]


class ShownTest(TableTest):
    def test_numbers_and_clicks(self):
        a = self.new_task(assignee=self.user("wim").pk)
        b = self.new_task(assignee=self.user("wim").pk, status="done")
        c = self.new_task(type="Defect")
        found = self.cells("type", "assignee")
        self.assertEqual(
            found,
            {("Task", "wim"): "2", ("Task", "none"): "0", ("Task", None): "2",
             ("Defect", "wim"): "0", ("Defect", "none"): "1", ("Defect", None): "1",
             (None, "wim"): "2", (None, "none"): "1", (None, None): "3"},
        )  # fmt: skip
        self.assertEqual(self.click("Task", "wim"), [a.pk, b.pk])
        self.assertEqual(self.click("Defect", "none"), [c.pk])
        self.assertEqual(self.cells("type", "assignee", status="open")[None, None], "2")
        self.assertEqual(self.click("Task", "wim"), [a.pk])
        found = self.cells("type", "status", field_1="assignee", is_1="is", value_1="me")
        self.assertEqual((found[None, None], found["Task", "done"]), ("2", "1"))
        self.assertEqual(self.cells("type", "status", assignee="9999")[None, None], "0")

    def test_every_hour_once(self):
        top = self.new_task()
        part = self.new_task(parent=top.pk, estimate="2.5", type="Defect")
        self.new_task(parent=top.pk, estimate="1")
        for task, time in ((top, "0:20"), (part, "1:30")):
            entries = {"day": "2027-05-01", "time": time, "work_kind": 1}
            self.assertEqual(self.wim.post(f"/t/{task.pk}/hours", entries).status_code, 302)
        found = self.cells("type", "project", cell_shows="estimate")
        self.assertEqual(
            (found["Task", "HALL"], found["Defect", "HALL"], found[None, None]), ("1", "2.5", "3.5")
        )
        self.assertEqual(
            self.cells("type", "project", cell_shows="estimate", type="Task")[None, None], "1"
        )
        found = self.cells("type", "project", cell_shows="hours")
        self.assertEqual(
            (found["Task", "HALL"], found["Defect", "HALL"], found[None, None]),
            ("0:20", "1:30", "1:50"),
        )

    def test_months_milestones_and_own_fields(self):
        own = self.field("Colour", "choice", entries="red\nblue")
        secret = self.field("Secret", "choice", entries="x", managers_only="on")
        shell = Milestone.objects.create(project=self.hall, name="Shell", day="2027-08-01")
        self.new_task(milestone=shell.pk, **{own.key: "blue"})
        done = self.new_task(client=self.boss, **{own.key: "red", secret.key: "x"})
        self.now = datetime(2027, 6, 2, 12, tzinfo=UTC)
        self.change(done, status="done")
        self.new_task()
        found = self.cells("created month", "closed month")
        self.assertEqual(
            [
                found[key]
                for key in (("2027-05", "2027-06"), ("2027-05", "none"), ("2027-06", "none"))
            ],
            ["1", "1", "1"],
        )
        found = self.cells("Colour", "milestone")
        columns = re.findall(r'<th scope="col">([^<]*)<', self.page)
        self.assertEqual(columns, ["Shell", "none", "Sum"])
        rows = re.findall(r'<th scope="row">([^<]*)<', self.page)
        self.assertEqual(rows, ["red", "blue", "none", "Sum"])
        self.assertEqual((found["blue", "Shell"], found["none", "none"]), ("1", "1"))
        self.assertEqual(self.click("red", "none"), [done.pk])
        self.assertEqual(self.cells("Secret", "status", self.boss)["x", "done"], "1")
        self.cells("Secret", "status", expected=422)
        self.assertNotIn(">Secret<", self.page)

    def test_projects(self):
        self.new_task()
        self.new_task("ROOF")
        self.assertEqual(self.cells("project", "status")[None, None], "2")
        self.assertEqual(self.cells("project", "status", self.guest)[None, None], "1")
        self.assertEqual(self.cells("project", "status", for_project="HALL")[None, None], "1")
        inside = self.cells("project", "status", for_project="HALL", with_inside="on")
        self.assertEqual(inside["ROOF", "new"], "1")
        Project.objects.filter(key="ROOF").update(archived_at=self.now)
        self.assertEqual(self.cells("project", "status")["ROOF", "new"], "1")
        self.assertEqual(
            self.guest.get("/table?rows=type&across=type&for_project=ROOF").status_code, 404
        )

    def test_file(self):
        self.new_task(title="x", assignee=self.user("wim").pk)
        answer = self.wim.get("/table.csv?rows=assignee&across=type&cell_shows=number")
        found = list(csv.reader(io.StringIO(answer.content.decode("utf-8-sig"))))
        self.assertEqual(
            found, [["Assigned to", "Task", "Sum"], ["wim", "1", "1"], ["Sum", "1", "1"]]
        )


class SendingTest(TableTest):
    def store(self, name="Load", client=None, **query):
        query = {"rows": "project", "across": "status", "status": "all"} | query
        entries = {"table_name": name, "query": urlencode(query)}
        answer = (client or self.boss).post("/table/save", entries)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return SavedTable.objects.get(name=name)

    def send(self, saved, to, *on, client=None, expected=302):
        entries = {"send_to": to, "send_on": on}
        answer = (client or self.boss).post(f"/table/{saved.pk}/sending", entries)
        self.assertEqual(answer.status_code, expected, self.error(answer))
        return answer

    def run_day(self, *day):
        answer = self.admin.get("/daily", {"day": date(*day).isoformat()})
        return int(re.search(r"saved tables: (\d+)", answer.content.decode())[1])

    def inbox(self, client):
        return client.get("/inbox").content.decode()

    def test_saved_again(self):
        saved = self.store()
        self.store("Load", rows="type")
        saved.refresh_from_db()
        self.assertEqual((SavedTable.objects.count(), saved.entries["rows"]), (1, "type"))
        page = self.boss.get("/table").content.decode()
        self.assertEqual(page.count('data-testid="table-row"'), 1)
        self.assertNotIn("Load", self.wim.get("/table").content.decode())
        for address in ("sending", "delete"):
            self.assertEqual(self.wim.post(f"/table/{saved.pk}/{address}").status_code, 404)
        own = self.field("Colour", "choice", entries="red")
        saved = self.store("Own", rows="Colour", field_1="Colour", is_1="is", value_1="red")
        own.name = "Paint"
        own.save()
        self.assertIn("rows=Paint", self.boss.get("/table").content.decode())

    def test_on_which_days(self):
        self.new_task()
        saved = self.store()
        self.send(saved, "wim, RITA", "Monday", "Thursday", "first of the month")
        days = [(2027, 5, 17), (2027, 5, 18), (2027, 5, 20), (2027, 6, 1), (2027, 6, 2)]
        self.assertEqual([self.run_day(*day) for day in days], [2, 0, 2, 2, 0])
        self.assertEqual(self.run_day(2027, 5, 17), 0)
        self.assertEqual(Message.objects.filter(reason="report", user=self.user("wim")).count(), 3)
        self.send(saved, "")
        self.assertEqual(self.run_day(2027, 5, 24), 0)

    def test_the_figures_stay(self):
        self.new_task()
        self.new_task("ROOF")
        self.join(self.roof, "boss", "worker")
        self.send(self.store(), "wim, guest", "Monday")
        self.assertEqual(self.run_day(2027, 5, 17), 2)
        self.new_task()
        page = self.inbox(self.wim)
        self.assertEqual((self.read(page)["ROOF", "new"], self.read(page)[None, None]), ("1", "2"))
        self.assertNotIn("ROOF", self.inbox(self.guest))  # with their own rights
        self.assertEqual(self.read(self.inbox(self.guest))[None, None], "1")
        message = Message.objects.get(reason="report", user=self.user("wim"))
        answer = self.wim.get(f"/inbox/{message.pk}/open", follow=True)
        self.assertEqual(self.read(answer.content.decode())[None, None], "2")
        self.assertEqual(self.guest.get(f"/inbox/{message.pk}/table").status_code, 404)
        # Whoever doesn't see one of the projects any more doesn't see the figures either.
        self.roof.memberships.all().delete()
        self.assertNotIn("sum-all", self.inbox(self.wim))
        self.assertEqual(self.wim.get(f"/inbox/{message.pk}/table").status_code, 404)

    def test_to_whom(self):
        self.join(self.roof, "boss", "worker")
        self.field("Secret", "choice", entries="x", managers_only="on")
        self.refuse(self.send(self.store(), "wim, nemo", "Monday", expected=422), "nemo")
        self.refuse(self.send(self.store(), "wim", expected=422), "days")
        self.refuse(self.send(self.store(), "", "Monday", expected=422), "people")
        saved = self.store("Roof", for_project="ROOF")
        self.refuse(self.send(saved, "guest", "Monday", expected=422), "ROOF")
        saved = self.store("Secret", rows="Secret")
        self.refuse(self.send(saved, "wim", "Monday", expected=422), "field")
        self.send(saved, "boss, Admin", "Monday")
        self.join(self.hall, "boss", "worker")
        self.assertEqual(self.run_day(2027, 5, 17), 1)

    def test_a_person_that_the_receiver_does_not_know(self):
        """Then nothing fits; the filter isn't just left out."""
        self.join(self.roof, "boss", "worker")
        self.join(self.roof, "olaf" if self.sign_up("olaf") else "", "worker")
        self.new_task("ROOF", assignee=self.user("olaf").pk)
        self.new_task()
        self.send(self.store(assignee=self.user("olaf").pk), "wim, guest", "Monday")
        self.run_day(2027, 5, 17)
        self.assertEqual(self.read(self.inbox(self.wim))[None, None], "1")
        self.assertEqual(self.read(self.inbox(self.guest))[None, None], "0")

    def test_by_itself(self):
        """At the beginning of the day, and not a second time when the first person comes"""
        self.send(self.store(), "wim", "Friday")
        inbox.daily._done = None
        self.addCleanup(setattr, inbox.daily, "_done", None)
        tables.sending.send_todays()
        self.assertEqual(Message.objects.filter(reason="report").count(), 1)
        tables.sending.send_todays()
        self.wim.get("/projects")
        self.assertEqual(Message.objects.filter(reason="report").count(), 1)
