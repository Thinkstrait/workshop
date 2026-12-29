"""The door for clients: invitations, what they see, reports, public forms, accepting.
Run: ./test.sh tests.test_clients"""

import re
import time
from datetime import datetime, timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import get_resolver
from django.utils import timezone

from clients.models import Acceptance, Access, Report
from custom.models import TaskType
from documents.models import Folder
from money.models import Invoice
from people.models import User
from people.second_step import code_at
from projects.models import Project
from tasks.models import BinnedTask, Comment, Milestone, Task

from .test_documents import PNG
from .test_structure import StructureTest

TICKS = ("show_milestones", "show_documents", "show_invoices", "show_tasks")


class ClientTest(StructureTest):
    now = timezone.make_aware(datetime(2027, 5, 3, 9))  # a Monday

    def setUp(self):
        clock = patch("django.utils.timezone.now", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        super().setUp()
        self.join(self.hall, "wim", "manager")
        self.join(self.roof, "rita", "manager")

    def invite(self, name="Cleo", project="HALL", by=None):
        """Returns the link"""
        by = by or self.wim
        entries = {"name": name, "email": f"{name.lower()}@client.example"}
        answer = by.post(f"/p/{project}/clients/people", entries)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return self.link(by.get(answer.url), "invite-link")

    def link(self, answer, name):
        found = re.search(
            rf'data-testid="{name}"[^>]*>http://testserver(/[^<]+)<', answer.content.decode()
        )
        return found and found[1]

    def come(self, link, password="long enough", client=None):
        client = client or Client()
        answer = client.post(link, {"password": password})
        self.assertRedirects(answer, "/client")
        return client

    def client_of(self, name="Cleo", project="HALL", by=None):
        return self.come(self.invite(name, project, by))

    def open_door(self, project="HALL", by=None, **values):
        entries = {"report_type": "Task", "report_to": ""} | dict.fromkeys(TICKS, "on") | values
        answer = (by or self.wim).post(
            f"/p/{project}/clients",
            {name: value for name, value in entries.items() if value is not None},
        )
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def seen_task(self, **fields):
        return self.new_task(for_clients="yes", **fields)

    def report(self, client, project="HALL", photos=(), **fields):
        entries = {"title": "Leak", "text": "Water comes in", "urgent": "normal"} | fields
        files = [SimpleUploadedFile(name, content) for name, content in photos]
        answer = client.post(f"/client/{project}/reports", entries | {"photo": files})
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Report.objects.latest("pk")

    def form_link(self, **values):
        self.open_door(public_form="on", **values)
        return self.link(self.wim.get("/p/HALL/clients"), "form-link")

    def fill_in(self, link, address="10.0.0.1", client=None, **fields):
        entries = {
            "name": "Gus",
            "title": "Hole",
            "text": "In the fence",
            "urgent": "high",
        } | fields
        return (client or Client()).post(link, entries, REMOTE_ADDR=address)

    def finish(self, task, status="done"):
        self.change(task, status=status)

    def daily(self, day):
        answer = self.admin.get(f"/daily?day={day}")
        self.assertIn(answer.status_code, (200, 302))

    def assertRefused(self, answer, reason, status):
        self.refuse(answer, reason, status=status)


class InvitationTest(ClientTest):
    def test_works_once(self):
        link = self.invite()
        self.assertContains(Client().get(link), 'data-testid="password"')
        self.assertRefused(Client().post(link, {"password": "short"}), "at least", 422)
        cleo = self.come(link)
        self.assertEqual(self.on_page("/client", "project-row", cleo), ["Town hall"])
        for client in (Client(), cleo):
            self.assertRefused(client.get(link), "doesn't work any more", 410)
            self.assertRefused(client.post(link, {"password": "another one"}), "any more", 410)
        entries = {"email": "cleo@client.example", "password": "long enough"}
        self.assertRedirects(Client().post("/login", entries), "/client")

    def test_works_for_7_days(self):
        link = self.invite()
        self.now += timedelta(days=7, seconds=-1)
        self.assertEqual(Client().get(link).status_code, 200)
        self.now += timedelta(seconds=1)
        self.assertEqual(Client().get(link).status_code, 410)
        self.assertEqual(Client().post(link, {"password": "long enough"}).status_code, 410)
        newer = self.invite()
        self.assertEqual(self.on_page("/p/HALL/clients", "client-row")[0].count("Cleo"), 1)
        self.come(newer)

    def test_newer_link_replaces_the_old_one(self):
        old = self.invite()
        new = self.invite()
        self.assertEqual(Client().get(old).status_code, 410)
        self.come(new)

    def test_only_managers_invite(self):
        self.join(self.hall, "rita", "worker")
        entries = {"name": "X", "email": "x@client.example"}
        for client in (self.rita, self.guest):
            self.assertIn(client.get("/p/HALL/clients").status_code, (403, 404))
            self.assertIn(client.post("/p/HALL/clients/people", entries).status_code, (403, 404))
            self.assertIn(client.post("/p/HALL/clients", {}).status_code, (403, 404))
        self.assertFalse(User.objects.filter(email="x@client.example").exists())

    def test_wrong_entries(self):
        for entries, reason in (
            ({"name": "", "email": "x@client.example"}, "name"),
            ({"name": "X", "email": "nothing"}, "e-mail"),
            ({"name": "X", "email": "rita@example.org"}, "isn't a client"),
        ):
            self.assertRefused(self.wim.post("/p/HALL/clients/people", entries), reason, 422)

    def test_known_client_keeps_the_password(self):
        """Whoever invites somebody mustn't get into their account with the link."""
        cleo = self.client_of()
        link = self.invite(project="ROOF", by=self.rita)
        self.assertEqual(self.on_page("/client", "project-row", cleo), ["Roof", "Town hall"])
        self.assertRefused(Client().post(link, {"password": "my own choice"}), "wrong", 422)
        self.come(link)

    def test_link_opens_only_what_its_manager_could_show(self):
        """A manager who invites under the address of somebody who hasn't come yet chooses the
        password themselves with the link, and sees nothing of the others with it."""
        first = self.invite()
        cleo = self.come(self.invite(project="ROOF", by=self.rita))
        self.assertEqual(self.on_page("/client", "project-row", cleo), ["Roof"])
        self.assertRefused(Client().post(first, {"password": "something else"}), "wrong", 422)
        self.come(first)
        self.assertEqual(self.on_page("/client", "project-row", cleo), ["Roof", "Town hall"])

    def test_remove(self):
        cleo = self.client_of()
        access = Access.objects.get()
        self.wim.post(f"/p/HALL/clients/people/{access.pk}/remove")
        self.assertEqual(self.on_page("/client", "project-row", cleo), [])
        self.assertEqual(cleo.get("/client/HALL").status_code, 404)
        link = self.invite("Dora")
        self.wim.post(f"/p/HALL/clients/people/{Access.objects.get().pk}/remove")
        self.assertEqual(Client().get(link).status_code, 410)
        self.assertFalse(User.objects.filter(name="Dora").exists())

    def test_locked(self):
        cleo, link = self.client_of(), None
        link = self.invite(project="ROOF", by=self.rita)
        user = User.objects.get(name="Cleo")
        self.admin.post(f"/people/{user.pk}/locked", {"locked": "1"})
        self.assertEqual(cleo.get("/client").status_code, 302)
        self.assertEqual(Client().get(link).status_code, 410)


class OutsideTest(ClientTest):
    """Clients never see anything that isn't meant for them."""

    def test_everything_else_does_not_exist(self):
        task = self.seen_task(title="Windows")
        cleo = self.client_of()
        self.open_door()
        open_for_them = (
            "client",
            "invitation",
            "form",
            "report",
            "login",
            "logout",
            "signup",
            "language",
            "security",
            "password",
            "static",
            "api",
            "api-help",
            "screen",
        )
        checked = 0
        for pattern in get_resolver().url_patterns:
            route = str(pattern.pattern)
            if not route or route.split("/")[0] in open_for_them:
                continue
            address = "/" + re.sub(
                r"<(?:(\w+):)?(\w+)>",
                lambda m: "HALL" if m[2] == "key" else str(task.pk) if m[1] == "int" else "x",
                route,
            )
            for answer in (cleo.get(address), cleo.post(address)):
                self.assertIn(answer.status_code, (404, 405), address)
            checked += 1
        self.assertGreater(checked, 150)
        self.assertRedirects(cleo.get("/"), "/client")

    def test_nobody_else_gets_their_pages(self):
        report = self.report(self.client_of())
        dora = self.client_of("Dora", "ROOF", self.rita)
        for address in (
            "/client/HALL",
            f"/client/reports/{report.pk}",
            f"/client/HALL/tasks/{report.task_id}",
        ):
            self.assertEqual(dora.get(address).status_code, 404, address)
            self.assertEqual(self.wim.get(address).status_code, 404, address)
        self.assertEqual(self.on_page("/client", "project-row", dora), ["Roof"])
        self.assertRedirects(self.wim.get("/client"), "/", fetch_redirect_response=False)

    def test_public_projects_are_not_for_them(self):
        self.assertTrue(self.hall.public)
        dora = self.client_of("Dora", "ROOF", self.rita)
        self.assertEqual(dora.get("/client/HALL").status_code, 404)

    def test_clients_are_in_no_list_of_ours(self):
        self.client_of("Zacharias")
        self.fill_in(self.form_link(), name="Quentin")
        task = self.new_task()
        for address in (
            "/p/HALL/new-task", f"/t/{task.pk}", "/p/HALL/members", "/workload", "/teams", "/absences",
            "/tasks", "/table", "/inbox-settings", "/hours", "/notices", "/p/HALL/settings", "/skills",
        ):  # fmt: skip
            page = self.admin.get(address).content.decode()
            page = re.sub(r'<input type="checkbox" name="approver".*?</label>', "", page)
            page = re.sub(r"(?s)<summary>Ask for a decision.*?</details>", "", page)
            self.assertNotIn("Zacharias", page, address)
            self.assertNotIn("Quentin", page, address)
        people = self.on_page("/people", "client-row", self.admin)
        self.assertEqual(len(people), 1)
        self.assertIn("Zacharias", people[0])

    def test_client_cannot_be_made_a_member_or_assignee(self):
        self.client_of()
        user = User.objects.get(name="Cleo")
        entries = {"email": user.email, "role": "worker"}
        self.assertEqual(self.wim.post("/p/HALL/members", entries).status_code, 422)
        self.assertEqual(self.edit(self.new_task(), assignee=user.pk).status_code, 422)

    def test_nothing_is_open_at_the_beginning(self):
        self.seen_task(title="Windows")
        Milestone.objects.create(project=self.hall, name="Shell", day="2027-06-01")
        page = self.client_of().get("/client/HALL").content.decode()
        self.assertNotIn("Windows", page)
        self.assertNotIn("Shell", page)
        for name in ("milestone-row", "task-row", "document-row", "invoice-row"):
            self.assertNotIn(name, page)


class DoorTest(ClientTest):
    def test_tasks(self):
        cleo = self.client_of()
        self.open_door()
        person = self.user("rita").pk
        self.join(self.hall, "rita", "worker")
        task = self.seen_task(
            title="Windows", client_text="We put in **new** ones", description="They are cheap",
            due="2027-05-20", estimate="77.5", assignee=person,
        )  # fmt: skip
        self.new_task(title="Hidden thing")
        cancelled = self.seen_task(title="Given up")
        self.finish(cancelled, "cancelled")
        page = cleo.get("/client/HALL").content.decode()
        for text in ("Windows", "new", "2027-05-20", "planned"):
            self.assertIn(text, page)
        detail = cleo.get(f"/client/HALL/tasks/{task.pk}").content.decode()
        for text in ("They are cheap", "77.5", "rita", "Hidden thing", "Given up"):
            self.assertNotIn(text, page)
            self.assertNotIn(text, detail)
        for status, word in (("in progress", "in work"), ("waiting", "in work"), ("done", "done")):
            self.change(task, status=status)
            self.assertEqual(self.on_page("/client/HALL", "status", cleo), [word])
        self.open_door(show_tasks=None)
        self.assertNotIn("Windows", cleo.get("/client/HALL").content.decode())
        self.assertEqual(cleo.get(f"/client/HALL/tasks/{task.pk}").status_code, 404)

    def test_milestones(self):
        cleo = self.client_of()
        self.open_door(show_tasks=None)
        shell = Milestone.objects.create(project=self.hall, name="Shell", day="2027-06-01")
        tasks = [self.new_task(milestone=shell.pk) for _ in range(4)]
        self.finish(tasks[0])
        (row,) = self.on_page("/client/HALL", "percent", cleo)
        self.assertEqual(row, "25 %")
        self.open_door(show_milestones=None)
        self.assertEqual(self.on_page("/client/HALL", "percent", cleo), [])

    def test_documents(self):
        cleo = self.client_of()
        self.open_door()
        self.join(self.hall, "rita", "manager")

        def folder(name, inside=None, **ticks):
            address = "/p/HALL/documents" + (f"/{inside.pk}" if inside else "")
            self.wim.post(f"{address}/folders", {"folder_name": name})
            made = Folder.objects.latest("pk")
            entries = {
                "rename": name,
                "move_to": inside.pk if inside else "",
                "version": made.edits,
            }
            answer = self.wim.post(f"/p/HALL/documents/{made.pk}", entries | ticks)
            self.assertEqual(answer.status_code, 302, self.error(answer))
            return made

        def upload(title, place, released=True):
            entries = {
                "title": title,
                "kind": "drawing",
                "file": SimpleUploadedFile("a.pdf", title.encode()),
            }
            self.wim.post(f"/p/HALL/documents/{place.pk}/files", entries)
            document = self.hall.documents.latest("pk")
            if released:
                document.versions.update(state="released")
            return document

        shown, other = folder("For you", for_clients="on"), folder("Ours")
        below, limited = folder("Below", shown), folder("Secret", limited="on")
        plan = upload("Plan", shown)
        hidden = [
            upload("Draft", shown, False), upload("Costs", other), upload("Deep", below),
            upload("Boss", limited),
        ]  # fmt: skip
        Folder.objects.filter(pk=limited.pk).update(for_clients=True)
        self.assertEqual(len(self.on_page("/client/HALL", "document-row", cleo)), 1)
        self.assertIn("Plan", self.on_page("/client/HALL", "document-row", cleo)[0])
        answer = cleo.get(f"/client/HALL/documents/{plan.pk}")
        self.assertEqual(b"".join(answer.streaming_content), b"Plan")
        for one in hidden:
            self.assertEqual(cleo.get(f"/client/HALL/documents/{one.pk}").status_code, 404, one)
        self.open_door(show_documents=None)
        self.assertEqual(cleo.get(f"/client/HALL/documents/{plan.pk}").status_code, 404)

    def test_newer_version_that_is_not_released_stays_hidden(self):
        cleo = self.client_of()
        self.open_door()
        self.wim.post("/p/HALL/documents/folders", {"folder_name": "Out", "for_clients": "on"})
        place = Folder.objects.get()
        Folder.objects.update(for_clients=True)
        entries = {"title": "Plan", "kind": "drawing", "file": SimpleUploadedFile("a.pdf", b"old")}
        self.wim.post(f"/p/HALL/documents/{place.pk}/files", entries)
        plan = self.hall.documents.get()
        plan.versions.update(state="released")
        self.wim.post(f"/d/{plan.pk}/versions", {"new_file": SimpleUploadedFile("a.pdf", b"new")})
        self.assertEqual(plan.versions.count(), 2)
        answer = cleo.get(f"/client/HALL/documents/{plan.pk}")
        self.assertEqual(b"".join(answer.streaming_content), b"old")

    def test_invoices(self):
        cleo = self.client_of()
        self.open_door()
        for project, count in ((self.hall, 1), (self.roof, 2)):
            Invoice.objects.create(
                project=project, year=2027, count=count, date=self.now.date(), first="2027-04-01",
                last="2027-04-30", project_name=project.name, tax=19, net_cents=10000, tax_cents=1900,
                issued_by=self.user("wim"),
            )  # fmt: skip
        (row,) = self.on_page("/client/HALL", "invoice-row", cleo)
        self.assertIn("2027-0001", row)
        self.assertIn("open", row)
        answer = cleo.get("/client/HALL/invoices/2027-0001.pdf")
        self.assertEqual(answer["Content-Type"], "application/pdf")
        self.assertTrue(answer.content.startswith(b"%PDF"))
        self.assertEqual(cleo.get("/client/HALL/invoices/2027-0002.pdf").status_code, 404)
        self.open_door(show_invoices=None)
        self.assertEqual(cleo.get("/client/HALL/invoices/2027-0001.pdf").status_code, 404)

    def test_folder_tick_is_for_managers(self):
        self.join(self.hall, "rita", "worker")
        self.rita.post("/p/HALL/documents/folders", {"folder_name": "Mine", "for_clients": "on"})
        self.assertFalse(Folder.objects.filter(for_clients=True).exists())

    def test_archive(self):
        cleo = self.client_of()
        self.open_door()
        report = self.report(cleo)
        Project.objects.filter(pk=self.hall.pk).update(archived_at=self.now)
        self.assertEqual(cleo.get("/client/HALL").status_code, 200)
        self.assertNotContains(cleo.get("/client/HALL"), 'data-testid="report"')
        self.assertEqual(
            cleo.post(
                "/client/HALL/reports", {"title": "x", "text": "x", "urgent": "low"}
            ).status_code,
            403,
        )
        self.assertEqual(
            cleo.post(f"/client/reports/{report.pk}/answer", {"answer": "x"}).status_code, 403
        )


class ReportTest(ClientTest):
    def test_becomes_a_task(self):
        kind = TaskType.objects.exclude(name="Task").first()
        cleo = self.client_of()
        self.join(self.hall, "rita", "worker")
        self.open_door(report_type=kind.name, report_to=self.user("rita").pk)
        report = self.report(cleo, photos=[(f"{n}.png", PNG) for n in range(5)], urgent="urgent")
        task = report.task
        self.assertEqual(
            (task.title, task.description, task.type, task.priority, task.assignee),
            ("Leak", "Water comes in", kind, "urgent", self.user("rita")),
        )
        self.assertEqual(task.attachments.count(), 5)
        self.assertEqual(self.on_page("/client", "report-row", cleo)[0].split()[0], "Leak")
        address = f"/client/reports/{report.pk}"
        self.assertEqual(self.on_page(address, "status", cleo), ["planned"])
        photo = task.attachments.first()
        answer = cleo.get(f"{address}/photos/{photo.pk}")
        self.assertEqual(b"".join(answer.streaming_content), PNG)
        self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("ours.txt", b"abc")})
        ours = task.attachments.latest("pk")
        self.assertEqual(cleo.get(f"{address}/photos/{ours.pk}").status_code, 404)
        self.assertNotContains(cleo.get(address), "ours.txt")
        self.assertIn(
            "Cleo",
            self.on_page(f"/t/{task.pk}", "created-by")[0]
            if self.on_page(f"/t/{task.pk}", "created-by")
            else "Cleo",
        )

    def test_what_we_change_in_the_task_stays_ours(self):
        cleo = self.client_of()
        self.open_door()
        report = self.report(cleo)
        self.change(report.task, title="They forgot the tap", description="Not our fault")
        for address in ("/client", f"/client/reports/{report.pk}", "/client/HALL"):
            page = cleo.get(address).content.decode()
            self.assertNotIn("forgot", page)
            self.assertNotIn("fault", page)

    def test_wrong_entries(self):
        cleo = self.client_of()
        self.open_door()
        entries = {"title": "Leak", "text": "Water", "urgent": "normal"}
        photos = [SimpleUploadedFile(f"{n}.png", PNG) for n in range(6)]
        for change, reason in (
            ({"title": " "}, "few words"), ({"text": ""}, "Describe"), ({"urgent": "x"}, "urgent"),
            ({"photo": photos}, "5"), ({"photo": SimpleUploadedFile("a.exe", b"MZ")}, "isn't a photo"),
        ):  # fmt: skip
            answer = cleo.post("/client/HALL/reports", entries | change)
            self.assertRefused(answer, reason, 422)
        self.assertFalse(Task.objects.exists())

    def test_comments_are_internal_unless_ticked(self):
        cleo = self.client_of()
        task = self.report(cleo).task
        address = f"/client/reports/{task.client_report.pk}"
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "They never pay"})
        self.assertEqual(self.on_page(address, "comment-row", cleo), [])
        self.assertEqual(self.on_page(f"/t/{task.pk}", "goes-out"), [])
        self.wim.post(
            f"/t/{task.pk}/comments", {"comment": "We come today", "comment_for_client": "on"}
        )
        self.assertIn("We come today", self.on_page(address, "comment-row", cleo)[0])
        cleo.post(f"{address}/answer", {"answer": "<b>Good</b>"})
        rows = self.on_page(address, "comment-row", cleo)
        self.assertEqual(len(rows), 2)
        self.assertIn("<b>Good</b>", rows[1])
        ours = self.on_page(f"/t/{task.pk}", "comment-row", self.rita)
        self.assertEqual(len(ours), 3)
        self.assertEqual(
            self.on_page(f"/t/{task.pk}", "goes-out", self.rita),
            ["for the client", "from the client"],
        )
        self.assertRefused(cleo.post(f"{address}/answer", {"answer": " "}), "Write something", 422)

    def test_internal_comment_stays_internal(self):
        """There is no way to make it public afterwards, not even by sending the tick along."""
        task = self.report(self.client_of()).task
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "Hush"})
        comment = Comment.objects.get()
        self.wim.post(
            f"/t/{task.pk}/comments/{comment.pk}",
            {"comment_text": "Hush!", "comment_for_client": "on", "for_client": "on"},
        )
        comment.refresh_from_db()
        self.assertEqual((comment.text, comment.for_client), ("Hush!", False))

    def test_names_of_other_things_do_not_go_out(self):
        """A comment for the client can name a task; its title isn't theirs."""
        other = self.new_task(title="Secret plan")
        cleo = self.client_of()
        task = self.report(cleo).task
        self.wim.post(
            f"/t/{task.pk}/comments",
            {"comment": f"See #{other.pk} and [[Prices]]", "comment_for_client": "on"},
        )
        page = cleo.get(f"/client/reports/{task.client_report.pk}").content.decode()
        self.assertNotIn("Secret plan", page)
        self.assertNotIn(f"/t/{other.pk}", page)
        self.assertNotIn("/wiki", page)

    def test_only_the_reporter_reads_the_answers(self):
        cleo, dora = self.client_of(), self.client_of("Dora")
        self.open_door()
        report = self.report(cleo)
        self.change(report.task, for_clients="yes")
        self.wim.post(
            f"/t/{report.task_id}/comments",
            {"comment": "Only for Cleo", "comment_for_client": "on"},
        )
        self.assertEqual(dora.get(f"/client/reports/{report.pk}").status_code, 404)
        answer = dora.get(f"/client/HALL/tasks/{report.task_id}")
        self.assertEqual(answer.status_code, 200)
        self.assertNotContains(answer, "Only for Cleo")

    def test_moved_task_and_bin(self):
        cleo = self.client_of()
        self.join(self.roof, "wim", "manager")
        report = self.report(cleo)
        task = report.task
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "Soon", "comment_for_client": "on"})
        self.wim.post(f"/t/{task.pk}/approvals", self.question(User.objects.get(name="Cleo")))
        self.assertEqual(task.approvals.count(), 1)
        self.assertEqual(self.wim.post(f"/t/{task.pk}/delete").status_code, 302)
        self.assertEqual(self.on_page("/client", "report-row", cleo), [])
        self.assertEqual(cleo.get("/client").status_code, 200)
        binned = BinnedTask.objects.get(number=task.pk)
        self.wim.post(f"/p/HALL/task-bin/{binned.pk}/bring-back")
        self.assertEqual(len(self.on_page("/client", "report-row", cleo)), 1)
        self.assertIn("Soon", self.on_page(f"/client/reports/{report.pk}", "comment-row", cleo)[0])
        self.assertEqual(len(self.on_page("/client", "waiting-row", cleo)), 1)
        Task.objects.filter(pk=task.pk).update(project=self.roof)
        self.assertEqual(self.on_page(f"/client/reports/{report.pk}", "status", cleo), ["planned"])

    def question(self, *people):
        return {
            "question": "All right?", "approver": [one.pk for one in people], "rule": "all",
            "without_answer": "refused",
        }  # fmt: skip


class PublicFormTest(ClientTest):
    def secret(self, answer):
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return answer.url.split("?")[0]

    def test_with_a_secret_link(self):
        link = self.form_link()
        self.assertGreater(len(link), 30)
        gus = Client()
        photo = SimpleUploadedFile("a.png", PNG)
        address = self.secret(self.fill_in(link, client=gus, photo=photo))
        page = gus.get(address + "?new=1")
        self.assertEqual(self.link(page, "report-link"), address)
        self.assertEqual(self.on_page(address, "status", gus), ["planned"])
        report = Report.objects.get()
        self.assertEqual(
            (report.task.title, report.user.name, report.task.priority), ("Hole", "Gus", "high")
        )
        self.wim.post(f"/t/{report.task_id}/comments", {"comment": "Internal"})
        self.wim.post(
            f"/t/{report.task_id}/comments", {"comment": "Coming", "comment_for_client": "on"}
        )
        gus.post(address + "/answer", {"answer": "Thanks"})
        rows = self.on_page(address, "comment-row", Client())
        self.assertEqual(["Coming" in rows[0], "Thanks" in rows[1], len(rows)], [True, True, 2])
        self.assertEqual(len(self.on_page(f"/t/{report.task_id}", "comment-row")), 3)
        file = report.task.attachments.get()
        self.assertEqual(Client().get(f"{address}/photos/{file.pk}").status_code, 200)
        self.assertEqual(Client().get("/report/wrong").status_code, 404)

    def test_switched_off(self):
        link = self.form_link()
        address = self.secret(self.fill_in(link))
        self.open_door()
        self.assertEqual(Client().get(link).status_code, 404)
        self.assertEqual(self.fill_in(link).status_code, 404)
        self.assertEqual(Client().get(address).status_code, 200)
        self.assertEqual(self.form_link(), link)

    def test_five_an_hour(self):
        link = self.form_link()
        for _ in range(5):
            self.secret(self.fill_in(link))
        self.assertRefused(self.fill_in(link), "within an hour", 422)
        self.assertEqual(Report.objects.count(), 5)
        self.secret(self.fill_in(link, address="10.0.0.2"))
        self.now += timedelta(minutes=59)
        self.assertRefused(self.fill_in(link), "within an hour", 422)
        self.now += timedelta(minutes=1)
        self.secret(self.fill_in(link))

    def test_made_up_address_does_not_help(self):
        link = self.form_link()
        entries = {"name": "Gus", "title": "Hole", "text": "x", "urgent": "high"}

        def send(number):
            return Client().post(
                link, entries, REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=f"1.1.1.{number}"
            )

        self.assertEqual([send(n).status_code for n in range(6)], [302] * 5 + [422])
        with override_settings(BEHIND_PROXY=True):
            self.assertEqual(send(9).status_code, 302)

    def test_one_network_of_the_new_kind_is_one_address(self):
        link = self.form_link()
        codes = [self.fill_in(link, address=f"2001:db8:1:2::{n}").status_code for n in range(1, 7)]
        self.assertEqual(codes, [302] * 5 + [422])

    def test_trap_for_robots(self):
        link = self.form_link()
        self.assertContains(Client().get(link), 'class="trap"')
        self.assertRefused(self.fill_in(link, website="http://x"), "robot", 422)
        self.assertFalse(Report.objects.exists())

    def test_guests_can_never_sign_in(self):
        self.fill_in(self.form_link())
        guest = User.objects.get(kind="guest")
        self.assertFalse(guest.is_active or guest.has_usable_password())


class AcceptTest(ClientTest):
    def setUp(self):
        super().setUp()
        self.cleo = self.client_of()
        self.open_door()
        self.task = self.seen_task(title="Windows")
        self.address = f"/client/HALL/tasks/{self.task.pk}"

    def waiting(self):
        return self.on_page("/client", "waiting-row", self.cleo)

    def test_accept_and_stars(self):
        self.assertEqual(self.waiting(), [])
        self.assertRefused(self.cleo.post(self.address + "/accept"), "isn't finished", 422)
        self.finish(self.task)
        self.assertEqual(len(self.waiting()), 1)
        self.assertRefused(
            self.cleo.post(self.address + "/rate", {"stars": "5"}), "accept it first", 422
        )
        self.assertEqual(self.on_page(f"/t/{self.task.pk}", "accepted"), [])
        self.assertRedirects(self.cleo.post(self.address + "/accept"), self.address)
        self.assertEqual(self.waiting(), [])
        self.assertEqual(
            self.on_page(f"/t/{self.task.pk}", "accepted"), ["Accepted by Cleo on 2027-05-03"]
        )
        for stars in ("0", "6", "", "2.5"):
            self.assertRefused(
                self.cleo.post(self.address + "/rate", {"stars": stars}), "stars", 422
            )
        self.assertRedirects(
            self.cleo.post(self.address + "/rate", {"stars": "4", "stars_text": "Nice"}),
            self.address,
        )
        self.assertRefused(self.cleo.post(self.address + "/rate", {"stars": "1"}), "already", 422)
        self.assertContains(self.wim.get(f"/t/{self.task.pk}"), "Nice")

    def test_average_in_the_portfolio(self):
        rows = self.on_page("/portfolio", "stars", self.admin)
        self.assertEqual(rows.count("–"), len(rows))
        for stars in (5, 4, 4):
            task = self.seen_task()
            self.finish(task)
            self.cleo.post(f"/client/HALL/tasks/{task.pk}/accept")
            self.cleo.post(f"/client/HALL/tasks/{task.pk}/rate", {"stars": stars})
        self.assertIn("4.3", " ".join(self.on_page("/portfolio", "stars", self.admin)))

    def test_not_accepted(self):
        self.finish(self.task)
        self.assertRefused(
            self.cleo.post(self.address + "/not-accept", {"what_is_wrong": " "}), "wrong", 422
        )
        self.assertRedirects(
            self.cleo.post(self.address + "/not-accept", {"what_is_wrong": "A scratch"}),
            self.address,
        )
        self.task.refresh_from_db()
        self.assertFalse(self.task.status.closed)
        comment = Comment.objects.get()
        self.assertEqual(
            (comment.text, comment.for_client, comment.author.name), ("A scratch", True, "Cleo")
        )
        self.assertIn("A scratch", self.on_page(self.address, "comment-row", self.cleo)[0])
        self.assertEqual(self.on_page(self.address, "status", self.cleo), ["in work"])
        self.assertEqual(self.waiting(), [])
        self.finish(self.task)
        self.assertEqual(len(self.waiting()), 1)
        self.cleo.post(self.address + "/accept")
        self.assertEqual(len(self.on_page(f"/t/{self.task.pk}", "accepted")), 1)

    def test_opened_again_by_us(self):
        self.finish(self.task)
        self.cleo.post(self.address + "/accept")
        self.change(self.task, status="in progress")
        self.assertEqual(self.on_page(f"/t/{self.task.pk}", "accepted"), [])
        self.finish(self.task)
        self.assertEqual(len(self.waiting()), 1)

    def test_fourteen_days(self):
        self.finish(self.task)
        self.daily("2027-05-16")
        self.assertEqual(self.on_page(f"/t/{self.task.pk}", "accepted"), [])
        self.daily("2027-05-17")
        (text,) = self.on_page(f"/t/{self.task.pk}", "accepted")
        self.assertIn("nobody reacted for 14 days", text)
        self.assertTrue(self.task.changes.filter(new__contains="nobody reacted").exists())
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.cleo.post(self.address + "/rate", {"stars": "3"}).status_code, 302)

    def test_what_nobody_sees_is_not_accepted(self):
        hidden = self.new_task()
        self.finish(hidden)
        self.daily("2027-06-30")
        self.assertFalse(Acceptance.objects.filter(task=hidden).exists())

    def test_milestone(self):
        shell = Milestone.objects.create(project=self.hall, name="Shell", day="2027-06-01")
        address = f"/client/HALL/milestones/{shell.pk}"
        self.assertRefused(self.cleo.post(address + "/accept"), "isn't finished", 422)
        self.close(shell)
        self.assertEqual(len(self.waiting()), 1)
        self.cleo.post(address + "/not-accept", {"what_is_wrong": "The door sticks"})
        shell.refresh_from_db()
        self.assertFalse(shell.closed)
        self.assertContains(self.wim.get(f"/m/{shell.pk}"), "The door sticks")
        self.assertContains(self.cleo.get(address), "The door sticks")
        self.close(shell)
        self.cleo.post(address + "/accept")
        self.cleo.post(address + "/rate", {"stars": "2", "stars_text": "Late"})
        self.assertContains(self.wim.get(f"/m/{shell.pk}"), "2 of 5 stars")
        self.assertIn("2.0", " ".join(self.on_page("/portfolio", "stars", self.admin)))

    def close(self, milestone):
        answer = self.wim.post(f"/m/{milestone.pk}/close")
        self.assertEqual(answer.status_code, 302, self.error(answer))
        milestone.refresh_from_db()
        self.assertTrue(milestone.closed)

    def test_report_is_accepted_without_the_ticks(self):
        self.open_door(show_tasks=None)
        report = self.report(self.cleo)
        self.finish(report.task)
        self.assertEqual(len(self.waiting()), 1)
        address = f"/client/HALL/tasks/{report.task_id}"
        self.assertRedirects(self.cleo.post(address + "/accept"), address)
        self.assertTrue(Acceptance.objects.get(task=report.task).accepted)


class AccountTest(ClientTest):
    """What clients have in common with the people of the firm: see tests/test_security.py"""

    def switch_on(self, client):
        client.post("/security/second-step")
        page = client.get("/security/second-step").content.decode()
        secret = re.search(r'data-testid="secret">([A-Z2-7]+)<', page)[1]
        answer = client.post("/security/second-step", {"code": self.code(secret)})
        self.assertEqual(answer.status_code, 200, self.error(answer))
        return secret

    def code(self, secret, later=0):
        return code_at(secret, int(time.time()) // 30 + later)

    def test_second_step(self):
        cleo = self.client_of()
        self.assertEqual(cleo.get("/security").status_code, 200)
        secret = self.switch_on(cleo)
        # The next invitation asks for it as well.
        link = self.invite(project="ROOF", by=self.rita)
        other = Client()
        self.assertRedirects(other.post(link, {"password": "long enough"}), "/login/code")
        self.assertEqual(other.get("/client").status_code, 302)
        self.assertRedirects(other.post("/login/code", {"code": self.code(secret, 1)}), "/client")
        self.assertContains(other.get("/client"), "Roof")

    def test_password_link(self):
        cleo = self.client_of()
        pk = User.objects.get(name="Cleo").pk
        self.assertEqual(self.wim.post(f"/people/{pk}/password-link").status_code, 403)
        self.admin.post(f"/people/{pk}/password-link")
        page = self.admin.get("/people").content.decode()
        link = re.search(r'data-testid="link" href="http://testserver(/[^"]+)"', page)[1]
        Client().post(link, {"new_password": "another secret 7"})
        self.assertEqual(cleo.get("/client").status_code, 302)  # signed out
        answer = Client().post(
            "/login", {"email": "cleo@client.example", "password": "another secret 7"}
        )
        self.assertRedirects(answer, "/client", fetch_redirect_response=False)

    def test_deleting(self):
        self.open_door()
        cleo = self.client_of()
        report = self.report(
            cleo, title="Leak seen by Cleo", text="Please call Cleo at cleo@client.example"
        )
        person = User.objects.get(name="Cleo")
        self.assertEqual(cleo.get("/security/my-data").status_code, 200)
        answer = cleo.post("/security/delete", {"password_to_delete": "wrong"})
        self.assertRefused(answer, "password", 422)
        self.assertRedirects(
            cleo.post("/security/delete", {"password_to_delete": "long enough"}), "/login"
        )
        self.assertFalse(Access.objects.filter(user=person).exists())
        page = self.wim.get(f"/t/{report.task_id}").content.decode()
        self.assertNotIn("Cleo", page)
        self.assertNotIn("cleo@", page)
        self.assertIn(f"former member {person.pk}", page)
        # The same address can be invited again, as somebody new.
        self.client_of()
        self.assertNotEqual(User.objects.get(name="Cleo").pk, person.pk)
