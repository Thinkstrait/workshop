import json
import re
from datetime import timedelta
from html import unescape
from unittest import mock

from django.test import Client
from django.utils import timezone

from api.models import Key
from custom.models import Field, TaskType
from hours.models import Entry
from tasks.models import Task
from tests.test_rules import RuleTest


class ApiTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.key = self.new_key(self.wim)

    def new_key(self, client, may_write=True, projects="", last_day="", **more):
        entries = {"name": "Gate", "projects": projects, "last_day": last_day} | more
        if may_write:
            entries["may_write"] = "on"
        answer = client.post("/keys", entries)
        self.assertEqual(answer.status_code, 200, self.error(answer))
        return self.on_page(answer, "new-key")[0]

    def on_page(self, answer, name):
        page = answer.content.decode()
        return re.findall(rf'data-testid="{name}"[^>]*>([^<]*)<', page)

    def ask(self, method, address, body=None, key=None, status=200):
        """What the answer says"""
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.answer = Client().generic(
            method,
            address,
            body or b"",
            "application/json",
            headers={"Authorization": f"Bearer {key or self.key}"},
        )
        said = json.loads(self.answer.content)
        self.assertEqual(self.answer.status_code, status, said)
        self.assertIn("X-Requests-Left", self.answer)
        return said

    def refuse(self, method, address, body=None, field=None, status=400, says="", **more):
        said = self.ask(method, address, body, status=status, **more)
        self.assertEqual(said.get("field"), field, said)
        self.assertIn(says, said["error"])

    def make(self, title="Sweep", project="HALL", status=201, **more):
        return self.ask(
            "POST", "/api/tasks", {"project": project, "title": title} | more, status=status
        )


class KeyTest(ApiTest):
    def test_kept_unreadable(self):
        found = Key.objects.get()
        self.assertNotIn(self.key, [str(value) for value in vars(found).values()])
        page = self.wim.get("/keys").content.decode()
        self.assertNotIn(self.key, page)
        self.assertIn(self.key[:6], page)

    def test_without_a_valid_key(self):
        for headers in ({}, {"Authorization": "Bearer nonsense"}, {"Authorization": self.key}):
            answer = Client().get("/api/tasks", headers=headers)
            self.assertEqual(answer.status_code, 401)
            self.assertIn("error", answer.json())
            self.assertIn("X-Requests-Left", answer)
        self.assertEqual(self.wim.get("/api/tasks").status_code, 401)  # signed in isn't enough

    def test_only_for_the_api(self):
        answer = Client().get("/projects", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(answer.status_code, 302)

    def test_last_day(self):
        today = timezone.localdate()
        key = self.new_key(self.wim, last_day=str(today))
        self.ask("GET", "/api/projects", key=key)
        Key.objects.update(last_day=today - timedelta(days=1))
        self.ask("GET", "/api/projects", key=key, status=401)
        self.assertRefused(
            self.wim.post("/keys", {"name": "x", "last_day": "2020-01-01"}), "ast day", 422
        )

    def test_withdraw(self):
        address = f"/keys/{Key.objects.get().pk}/withdraw"
        self.assertEqual(self.rita.post(address).status_code, 404)
        self.ask("GET", "/api/projects")
        self.wim.post(address)
        self.ask("GET", "/api/projects", status=401)

    def test_administrator(self):
        self.assertEqual(self.wim.get("/all-keys").status_code, 403)
        page = self.admin.get("/all-keys")
        self.assertContains(page, "wim")
        self.assertContains(page, 'data-testid="key-row"')
        self.assertNotContains(page, self.key)
        self.admin.post(f"/all-keys/{Key.objects.get().pk}/withdraw")
        self.ask("GET", "/api/projects", status=401)

    def test_only_reading(self):
        key = self.new_key(self.wim, may_write=False)
        task = self.make()
        self.ask("GET", f"/api/tasks/{task['number']}", key=key)
        for method, address in (
            ("POST", "/api/tasks"),
            ("PATCH", f"/api/tasks/{task['number']}"),
            ("DELETE", f"/api/tasks/{task['number']}"),
            ("POST", f"/api/tasks/{task['number']}/comments"),
            ("POST", f"/api/tasks/{task['number']}/hours"),
            ("POST", f"/api/tasks/{task['number']}/files?name=a"),
        ):
            self.refuse(method, address, {"version": 1}, status=403, key=key)

    def test_certain_projects(self):
        hall, roof = self.make(), self.make(project="ROOF")
        key = self.new_key(self.wim, projects="roof")
        said = self.ask("GET", "/api/tasks", key=key)
        self.assertEqual([one["number"] for one in said["tasks"]], [roof["number"]])
        self.assertEqual(
            [p["key"] for p in self.ask("GET", "/api/projects", key=key)["projects"]], ["ROOF"]
        )
        self.ask("GET", f"/api/tasks/{hall['number']}", key=key, status=404)
        self.ask("POST", "/api/tasks", {"project": "HALL", "title": "x"}, key=key, status=404)
        entries = {"name": "x", "projects": "ROOF, NOPE"}
        self.assertRefused(self.wim.post("/keys", entries), "NOPE", 422)
        self.assertRefused(self.guest.post("/keys", {"name": "x", "projects": "ROOF"}), "ROOF", 422)

    def test_never_more_than_the_owner(self):
        number = self.make(project="ROOF")["number"]
        self.join(self.roof, "wim", "reader")
        self.ask("GET", f"/api/tasks/{number}")
        self.ask("PATCH", f"/api/tasks/{number}", {"version": 1, "title": "x"}, status=403)
        self.roof.memberships.all().delete()
        self.ask("GET", f"/api/tasks/{number}", status=404)
        self.user("wim").set_locked(True)
        self.ask("GET", "/api/projects", status=401)

    def test_limit(self):
        with mock.patch("api.usage.time.time") as clock:
            clock.return_value = 1_000_000.0
            for left in range(99, -1, -1):
                self.ask("GET", "/api/projects")
                self.assertEqual(self.answer["X-Requests-Left"], str(left))
            self.ask("GET", "/api/projects", status=429)
            self.assertEqual(self.answer["X-Requests-Left"], "0")
            self.ask("GET", "/api/projects", key=self.new_key(self.wim))  # each key for itself
            clock.return_value += 61
            self.ask("GET", "/api/projects")
            self.assertEqual(self.answer["X-Requests-Left"], "99")

    def test_page_that_describes_it(self):
        for client in (Client(), self.guest):
            self.assertContains(client.get("/api-help"), "X-Signature")


class TasksTest(ApiTest):
    def test_one_task(self):
        Field.objects.create(name="Colour", kind="text")
        entries = {
            "description": "well", "type": "Task", "priority": "high", "assignee": "rita@example.org",
            "start": "2027-05-10", "due": "2027-05-14", "estimate": 2.5, "reference": "A-1",
            "fields": {"Colour": "red"},
        }  # fmt: skip
        self.join(self.hall, "rita", "worker")
        task = self.make(**entries)
        self.assertEqual(
            task,
            {"number": task["number"], "version": 1, "project": "HALL", "title": "Sweep",
             "status": "new", "percent": 0, "parent": None} | entries,
        )  # fmt: skip
        self.assertEqual(self.ask("GET", f"/api/tasks/{task['number']}"), task)
        child = self.make(parent=task["number"])
        self.assertEqual(child["parent"], task["number"])

    def test_same_reference_is_made_once(self):
        first = self.make(reference="A-1")
        again = self.make("Other", reference="A-1", status=200)
        self.assertEqual(again["number"], first["number"])
        self.assertEqual(again["title"], "Sweep")
        self.assertNotEqual(self.make(project="ROOF", reference="A-1")["number"], first["number"])

    def test_change_needs_the_version(self):
        number = self.make()["number"]
        address = f"/api/tasks/{number}"
        self.refuse("PATCH", address, {"title": "x"}, field="version")
        task = self.ask("PATCH", address, {"version": 1, "title": "Mop"})
        self.assertEqual((task["title"], task["version"]), ("Mop", 2))
        self.refuse("PATCH", address, {"version": 1, "title": "x"}, field="version", status=409)
        self.assertEqual(self.ask("GET", address)["title"], "Mop")

    def test_only_what_is_sent_changes(self):
        task = self.make(description="well", due="2027-05-14", estimate=3)
        changed = self.ask("PATCH", f"/api/tasks/{task['number']}", {"version": 1, "due": None})
        self.assertEqual(changed, task | {"due": None, "version": 2})

    def test_errors_say_what_and_where(self):
        for field, value in (
            ("title", ""), ("type", "Nope"), ("status", "nope"), ("priority", "nope"),
            ("assignee", "nobody@example.org"), ("start", "14.05.2027"), ("due", "2027-02-30"),
            ("estimate", "much"), ("percent", 101), ("parent", 999), ("fields", {"Nope": 1}), ("titel", "x"),
        ):  # fmt: skip
            with self.subTest(field):
                body = {"project": "HALL", "title": "x", field: value}
                said = self.ask("POST", "/api/tasks", body, status=400)
                self.assertTrue(
                    said["field"].startswith("Nope" if field == "fields" else field), said
                )
        self.refuse("POST", "/api/tasks", b"{", says="JSON")
        self.refuse("POST", "/api/tasks", b"[1]", says="object")
        self.refuse("POST", "/api/tasks", {"title": "x"}, field="project")
        self.assertFalse(Task.objects.exists())

    def test_rules_of_the_pages(self):
        body = {"project": "HALL", "title": "x", "start": "2027-05-14", "due": "2027-05-10"}
        said = self.ask("POST", "/api/tasks", body, status=400)
        page = self.wim.post(
            "/p/HALL/new-task",
            {"title": "x", "type": "Task", "priority": "normal", "start": "2027-05-14", "due": "2027-05-10"},
        )  # fmt: skip
        self.assertIn(said["error"], unescape(self.error(page)))

    def test_not_allowed(self):
        rita = self.new_key(self.rita)
        number = self.make()["number"]
        self.refuse("POST", "/api/tasks", {"project": "HALL", "title": "x"}, status=403, key=rita)
        guest = self.new_key(self.guest)
        secret = self.make(project="ROOF")["number"]
        self.ask("GET", f"/api/tasks/{secret}", status=404, key=guest)
        self.ask("GET", "/api/tasks/999", status=404)
        self.ask("GET", "/api/nothing", status=404)
        self.ask("DELETE", f"/api/tasks/{number}", status=403, key=rita)

    def test_delete(self):
        number = self.make()["number"]
        self.join(self.hall, "wim", "manager")
        self.ask("DELETE", f"/api/tasks/{number}")
        self.ask("GET", f"/api/tasks/{number}", status=404)
        self.assertFalse(Task.objects.filter(pk=number).exists())

    def test_list(self):
        self.join(self.hall, "rita", "worker")
        self.make("Sweep the hall", assignee="wim@example.org")
        self.make("Mop the hall", assignee="rita@example.org")
        done = self.make("Old")
        self.ask("PATCH", f"/api/tasks/{done['number']}", {"version": 1, "status": "done"})
        self.make("Roof", project="ROOF")

        def titles(query):
            return [one["title"] for one in self.ask("GET", f"/api/tasks?{query}")["tasks"]]

        self.assertEqual(len(titles("")), 4)
        self.assertEqual(titles("project=HALL"), ["Sweep the hall", "Mop the hall", "Old"])
        self.assertEqual(len(titles("project=HALL&status=all")), 3)
        self.assertEqual(titles("project=HALL&status=open"), ["Sweep the hall", "Mop the hall"])
        self.assertEqual(titles("status=done"), ["Old"])
        self.assertEqual(titles("search=mop"), ["Mop the hall"])
        self.assertEqual(titles("assignee=me"), ["Sweep the hall"])
        self.assertEqual(titles("assignee=rita@example.org"), ["Mop the hall"])
        self.refuse("GET", "/api/tasks?status=nope", field="status")
        self.refuse("GET", "/api/tasks?assignee=no@example.org", field="assignee")
        self.refuse("GET", "/api/tasks?page=x", field="page")
        self.ask("GET", "/api/tasks?project=NOPE", status=404)

    def test_pages(self):
        kind = TaskType.objects.first()
        for i in range(51):
            Task.objects.create(
                project=self.hall, title=f"T{i}", created_by=self.user("wim"), type=kind
            )
        first = self.ask("GET", "/api/tasks?project=HALL")
        self.assertEqual((first["total"], first["page"], len(first["tasks"])), (51, 1, 50))
        second = self.ask("GET", "/api/tasks?project=HALL&page=2")
        self.assertEqual((second["total"], second["page"], len(second["tasks"])), (51, 2, 1))
        self.assertEqual(self.ask("GET", "/api/tasks?project=HALL&page=3")["tasks"], [])

    def test_fields_for_managers(self):
        Field.objects.create(name="Cost", kind="number", managers_only=True)
        task = self.make()
        self.assertEqual(task["fields"], {})
        self.refuse(
            "PATCH",
            f"/api/tasks/{task['number']}",
            {"version": 1, "fields": {"Cost": 1}},
            field="Cost",
        )
        self.join(self.hall, "wim", "manager")
        self.assertEqual(self.ask("GET", f"/api/tasks/{task['number']}")["fields"], {"Cost": None})


class AroundTasksTest(ApiTest):
    def setUp(self):
        super().setUp()
        self.number = self.make()["number"]

    def test_comment(self):
        address = f"/api/tasks/{self.number}/comments"
        self.ask("POST", address, {"text": "It drips"}, status=201)
        self.assertContains(self.wim.get(f"/t/{self.number}"), "It drips")
        self.refuse("POST", address, {"text": " "}, field="text")

    def test_hours(self):
        address = f"/api/tasks/{self.number}/hours"
        entries = {"day": "2026-05-14", "time": "1:30", "kind": "craft", "note": "x"}
        self.ask("POST", address, entries, status=201)
        entry = Entry.objects.get()
        self.assertEqual((entry.minutes, entry.user.name), (90, "wim"))
        for field, value in (("day", "2026-13-01"), ("time", "abc"), ("kind", "nope")):
            self.refuse("POST", address, entries | {field: value}, field=field)

    def test_files(self):
        address = f"/api/tasks/{self.number}/files"
        content = bytes(range(256))
        number = self.ask("POST", f"{address}?name=pl%C3%A4n.pdf", content, status=201)["id"]
        answer = Client().get(
            f"/api/files/{number}", headers={"Authorization": f"Bearer {self.key}"}
        )
        self.assertEqual(b"".join(answer), content)
        self.refuse("POST", address, content, field="name")
        self.ask("GET", "/api/files/999", status=404)
        # A file of a task that somebody can't see doesn't exist for them.
        self.hall.public = False
        self.hall.save()
        self.ask("GET", f"/api/files/{number}", key=self.new_key(self.guest), status=404)

    def test_lists(self):
        self.join(self.hall, "wim", "manager")
        self.wim.post("/p/HALL/milestones", {"name": "Roof on", "day": "2027-06-01"})
        projects = self.ask("GET", "/api/projects")["projects"]
        self.assertEqual([one["key"] for one in projects], ["HALL", "ROOF"])
        people = self.ask("GET", "/api/people")["people"]
        self.assertIn("rita@example.org", [one["email"] for one in people])
        found = self.ask("GET", "/api/milestones?project=HALL")["milestones"]
        self.assertEqual([one["name"] for one in found], ["Roof on"])
        self.ask("GET", "/api/milestones?project=NOPE", status=404)

    def test_archive(self):
        self.ask("PATCH", f"/api/tasks/{self.number}", {"version": 1, "status": "done"})
        self.join(self.hall, "wim", "manager")
        type(self.hall).objects.filter(pk__in=[self.hall.pk, self.roof.pk]).update(
            archived_at=timezone.now()
        )
        self.ask("GET", f"/api/tasks/{self.number}")
        said = self.ask(
            "PATCH", f"/api/tasks/{self.number}", {"version": 2, "title": "x"}, status=403
        )
        self.assertIn("archive", said["error"])
        self.ask("POST", f"/api/tasks/{self.number}/comments", {"text": "x"}, status=403)
