"""The rules of the workshop, tested through the pages. Run: ./test.sh"""

import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

import inbox.daily
from people.models import User
from projects.models import Membership, Project
from tasks.models import Attachment, Task

FILES = tempfile.mkdtemp(prefix="workshop-test-")
TASK = {"title": "Clean the gutter", "type": "Task", "priority": "normal"}


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"], MEDIA_ROOT=FILES
)
class RuleTest(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(FILES, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        """The same for all tests of a class, so it is made only once. Each one gets it fresh."""
        settings.PROTOCOL.unlink(missing_ok=True)
        cls.cookies = {}
        for name in ("admin", "wim", "rita", "guest"):
            cls.cookies[name] = cls().sign_up(name).cookies.output(header="")
        # Some tests are about a day in the future.
        Session.objects.update(expire_date=timezone.now() + timedelta(days=3650))
        # Here they work every day; tests/test_timeline.py is about the free days.
        cls.hall = Project.objects.create(
            key="HALL", name="Town hall", public=True, works_on="1234567"
        )
        cls.roof = Project.objects.create(
            key="ROOF", name="Roof", parent=cls.hall, works_on="1234567"
        )
        for project in (cls.hall, cls.roof):
            cls().join(project, "wim", "worker")
            cls().join(project, "rita", "reader")
        cls.protocol = settings.PROTOCOL.read_bytes()

    def setUp(self):
        settings.PROTOCOL.write_bytes(self.protocol)
        inbox.daily._done = timezone.localdate()  # tests/test_inbox.py is about the daily work
        self.admin, self.wim, self.rita, self.guest = map(self._again, self.cookies.values())

    def _again(self, cookies):
        client = Client()
        client.cookies.load(cookies)
        return client

    def sign_up(self, name):
        client = Client()
        answer = client.post(
            "/signup", {"name": name, "email": f"{name}@Example.org", "password": "long enough"}
        )
        self.assertRedirects(answer, "/projects", fetch_redirect_response=False)
        return client

    def user(self, name):
        return User.objects.get(name=name)

    def join(self, project, name, role):
        Membership.objects.update_or_create(
            project=project, user=self.user(name), defaults={"role": role}
        )

    def new_task(self, project="HALL", client=None, **fields):
        answer = (client or self.wim).post(f"/p/{project}/new-task", TASK | fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Task.objects.get(pk=answer.url.removeprefix("/t/"))

    def save(self, client, task, **fields):
        """Saves the page of the task as it was when the given task was read."""
        entries = TASK | {
            "title": task.title,
            "status": task.status,
            "assignee": task.assignee_id or "",
            "percent": task.percent,
            "version": task.version,
        }
        return client.post(f"/t/{task.pk}", entries | fields)

    def error(self, answer):
        found = re.search(r'data-testid="error">(.*?)</div>', answer.content.decode(), re.DOTALL)
        return found and found[1]

    def assertRefused(self, answer, reason, status):
        self.assertEqual(answer.status_code, status)
        self.assertIn(reason, self.error(answer) or "")

    def titles(self, client, address):
        page = client.get(address).content.decode()
        return re.findall(r'data-testid="open"[^>]*>(.*?)</a>', page)


class PeopleTest(RuleTest):
    def test_only_the_first_person_is_administrator(self):
        self.assertEqual([u.name for u in User.objects.filter(is_admin=True)], ["admin"])
        self.assertRefused(self.wim.get("/people"), "administrator", 403)
        self.assertRefused(self.wim.get("/new-project"), "administrator", 403)

    def test_email_is_used_once(self):
        entries = {"name": "x", "email": "WIM@example.org", "password": "long enough"}
        self.assertRefused(Client().post("/signup", entries), "already an account", 422)

    def test_locking(self):
        address = f"/people/{self.user('wim').pk}/locked"
        self.assertEqual(self.wim.post(address, {"locked": "0"}).status_code, 403)
        self.admin.post(address, {"locked": "1"})
        self.assertRedirects(self.wim.get("/projects"), "/login?next=/projects")
        entries = {"email": "wim@example.org", "password": "long enough"}
        self.assertRefused(self.wim.post("/login", entries), "locked", 422)
        self.admin.post(address, {"locked": "0"})
        self.assertRedirects(self.wim.post("/login", entries), "/my-tasks")

    def test_unlocking_does_not_revive_old_sessions(self):
        address = f"/people/{self.user('wim').pk}/locked"
        self.admin.post(address, {"locked": "1"})
        self.admin.post(address, {"locked": "0"})
        self.assertEqual(self.wim.get("/projects").status_code, 302)

    def test_administrator_cannot_be_locked(self):
        address = f"/people/{self.user('admin').pk}/locked"
        self.assertEqual(self.admin.post(address, {"locked": "1"}).status_code, 422)

    def test_login_leads_only_to_own_pages(self):
        entries = {"email": "wim@example.org", "password": "long enough"}
        answer = Client().post("/login", entries | {"next": "https://example.com/"})
        self.assertEqual(answer.url, "/my-tasks")


class ProjectTest(RuleTest):
    def test_private_project_does_not_exist_for_others(self):
        task = self.new_task("ROOF", title="Hidden beam", assignee=self.user("wim").pk)
        self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("a.txt", b"a")})
        file = f"/t/{task.pk}/files/{task.attachments.get().pk}"
        for address in ("/p/ROOF", "/p/ROOF/tasks", "/p/ROOF/members", f"/t/{task.pk}", file):
            self.assertEqual(self.guest.get(address).status_code, 404, address)
            self.assertEqual(self.rita.get(address).status_code, 200, address)
            self.assertEqual(self.admin.get(address).status_code, 200, address)
            self.assertEqual(Client().get(address).status_code, 302, address)
        for address in ("/projects", "/p/HALL"):
            self.assertNotContains(self.guest.get(address), "ROOF")
            self.assertContains(self.rita.get(address), "ROOF")
        for address in ("/search?search=beam", f"/search?search={task.pk}"):
            self.assertEqual(self.titles(self.guest, address), [])
            self.assertEqual(self.titles(self.rita, address), ["Hidden beam"])
        self.assertEqual(self.titles(self.guest, "/p/HALL/tasks?status=open&with_inside=on"), [])
        self.assertEqual(self.titles(self.wim, "/my-tasks"), ["Hidden beam"])
        self.roof.memberships.all().delete()
        self.assertEqual(self.titles(self.wim, "/my-tasks"), [])

    def test_roles(self):
        for client in (self.wim, self.rita, self.guest):
            self.assertRefused(client.get("/p/HALL/settings"), "manager", 403)
            entries = {"email": "guest@example.org", "role": "manager"}
            self.assertRefused(client.post("/p/HALL/members", entries), "manager", 403)
        for client in (self.rita, self.guest):
            self.assertRefused(client.post("/p/HALL/new-task", TASK), "workers", 403)
        self.join(self.hall, "rita", "manager")
        entries = {"email": "Guest@example.org", "role": "worker"}
        self.assertRedirects(self.rita.post("/p/HALL/members", entries), "/p/HALL/members")
        self.assertEqual(self.guest.get("/p/HALL/new-task").status_code, 200)

    def test_hidden_parent_is_neither_shown_nor_lost(self):
        Project.objects.filter(key="HALL").update(public=False)
        self.hall.memberships.all().delete()
        self.join(self.roof, "rita", "manager")
        page = self.rita.get("/p/ROOF/settings")
        self.assertNotContains(page, "HALL")
        entries = {"name": "New roof", "parent": "", "version": 1}
        self.assertRedirects(self.rita.post("/p/ROOF/settings", entries), "/p/ROOF")
        self.roof.refresh_from_db()
        self.assertEqual((self.roof.name, self.roof.parent), ("New roof", self.hall))

    def test_no_circles_and_no_lost_settings(self):
        entries = {"name": "Town hall", "parent": "ROOF", "version": 1}
        self.assertRefused(self.admin.post("/p/HALL/settings", entries), "inside", 422)
        entries["parent"] = ""
        self.assertRedirects(self.admin.post("/p/HALL/settings", entries), "/p/HALL")
        self.assertRefused(self.admin.post("/p/HALL/settings", entries), "somebody else", 409)

    def test_key(self):
        for key, reason in (("HALL", "already"), ("A B", "capitals"), ("", "key")):
            answer = self.admin.post("/new-project", {"name": "x", "key": key})
            self.assertRefused(answer, reason, 422)


class TaskTest(RuleTest):
    def test_what_is_refused(self):
        for fields, reason in (
            ({"title": "  "}, "needs a title"),
            ({"start": "2027-05-14", "due": "2027-05-13"}, "before the first"),
            ({"due": "14.05.2027"}, "2027-05-14"),
            ({"percent": "101"}, "0 to 100"),
            ({"estimate": "-1"}, "less than 0"),
            ({"assignee": self.user("rita").pk}, "manager or worker"),
            ({"assignee": self.user("admin").pk}, "manager or worker"),
        ):
            answer = self.wim.post("/p/HALL/new-task", TASK | fields)
            self.assertRefused(answer, reason, 422)
        self.assertFalse(Task.objects.exists())

    def test_done_is_100_percent(self):
        task = self.new_task(percent=30)
        self.save(self.wim, task, status="done", percent="nonsense")
        task.refresh_from_db()
        self.assertEqual((task.status.name, task.percent), ("done", 100))

    def test_history(self):
        task = self.new_task(estimate="8")
        self.save(self.wim, task, estimate="8.00", description="a\r\nb")
        self.save(self.wim, Task.objects.get(), estimate="8", description="a\nb", percent="5")
        changes = [(c.field, c.old, c.new, c.user.name) for c in task.changes.all()]
        self.assertEqual(
            changes, [("percent", "0", "5", "wim"), ("description", "", "a\nb", "wim")]
        )

    def test_second_save_is_refused_and_nothing_is_lost(self):
        opened = self.new_task()
        self.save(self.wim, opened, title="By Wim")
        self.admin.post(f"/t/{opened.pk}/comments", {"comment": "doesn't count"})
        answer = self.save(self.admin, opened, title="By the admin", percent="50")
        self.assertRefused(answer, "Not saved", 409)
        task = Task.objects.get()
        self.assertEqual((task.title, task.percent, task.version), ("By Wim", 0, 2))
        # The form combines both, and lists what found no place.
        form = answer.context["form"].initial
        self.assertEqual((form["title"], form["percent"], form["version"]), ("By Wim", "50", 2))
        self.assertEqual(answer.context["not_taken"], [("Title", "By the admin")])

    def test_comment_does_not_count_as_change(self):
        opened = self.new_task()
        self.admin.post(f"/t/{opened.pk}/comments", {"comment": "Hello"})
        self.assertRedirects(self.save(self.wim, opened, title="x"), f"/t/{opened.pk}")

    def test_former_member_keeps_the_task_when_others_edit_it(self):
        task = self.new_task(assignee=self.user("wim").pk)
        self.hall.memberships.filter(user=self.user("wim")).delete()
        self.save(self.admin, task, title="New title")
        task.refresh_from_db()
        self.assertEqual((task.title, task.assignee), ("New title", self.user("wim")))

    def test_only_own_comments_can_be_corrected(self):
        task = self.new_task()
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "Helo"})
        address = f"/t/{task.pk}/comments/{task.comments.get().pk}"
        for client in (self.admin, self.rita):
            answer = client.post(address, {"comment_text": "Changed"})
            self.assertRefused(answer, "Only the person", 403)
        self.wim.post(address, {"comment_text": "Hello"})
        self.assertEqual(task.comments.get().text, "Hello")

    def test_reader_only_looks(self):
        task = self.new_task()
        page = self.rita.get(f"/t/{task.pk}").content.decode()
        self.assertIn("Clean the gutter", page)
        for name in ("save", "comment", "add-comment", "file", "add-file"):
            self.assertNotIn(f'data-testid="{name}"', page)
        self.assertEqual(self.save(self.rita, task, title="x").status_code, 403)
        for address, entries in (
            ("comments", {"comment": "x"}),
            ("files", {"file": SimpleUploadedFile("a.txt", b"a")}),
        ):
            answer = self.rita.post(f"/t/{task.pk}/{address}", entries)
            self.assertEqual(answer.status_code, 403)

    def test_files(self):
        task = self.new_task()
        for name, content in (("Süd.html", b"<script>"), ("empty.txt", b"")):
            self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile(name, content)})
            file = Attachment.objects.last()
            answer = self.rita.get(f"/t/{task.pk}/files/{file.pk}")
            self.assertEqual(b"".join(answer.streaming_content), content)
            self.assertTrue(answer["Content-Disposition"].startswith("attachment"))
        self.assertTrue(all(len(p.name) == 36 for p in Path(FILES).iterdir()))


class ListTest(RuleTest):
    def test_project_list(self):
        self.new_task(title="Open", description="with SCHÄDEN")
        done = self.new_task(title="Finished", type="Defect", assignee=self.user("wim").pk)
        self.save(self.wim, done, status="done", type="Defect")
        self.new_task("ROOF", title="Inside")
        for query, expected in (
            ("", ["Open"]),
            ("?status=all", ["Open", "Finished"]),
            ("?status=done", ["Finished"]),
            ("?status=all&type=Defect", ["Finished"]),
            (f"?status=all&assignee={self.user('wim').pk}", ["Finished"]),
            ("?status=all&assignee=nobody", ["Open"]),
            ("?search=schäden", ["Open"]),
            ("?search=%25", []),
            ("?with_inside=on", ["Open", "Inside"]),
            ("?status=nonsense&assignee=x", ["Open"]),
        ):
            self.assertEqual(self.titles(self.wim, f"/p/HALL/tasks{query}"), expected, query)

    def test_my_tasks(self):
        today, me = timezone.localdate(), self.user("wim").pk
        for title, days in (("later", 5), ("none", None), ("late", -1), ("today", 0)):
            due = "" if days is None else today + timedelta(days=days)
            self.new_task(title=title, assignee=me, due=due)
        done = self.new_task(title="done", assignee=me, due=today)
        self.save(self.wim, done, status="done")
        self.new_task(title="not mine")
        self.assertEqual(self.titles(self.wim, "/my-tasks"), ["late", "today", "later", "none"])
        self.assertContains(self.wim.get("/my-tasks"), 'data-testid="late"', count=1)

    def test_search(self):
        first = self.new_task(title="Oak beam")
        second = self.new_task(title=f"Like {first.pk}")
        self.wim.post(f"/t/{second.pk}/comments", {"comment": "Use larch"})
        for text, expected in (
            ("BEAM oak", ["Oak beam"]),
            ("larch", [second.title]),
            (f"%23{first.pk}", ["Oak beam"]),
            (str(first.pk), ["Oak beam", second.title]),
            ("", []),
            ("9" * 30, []),
        ):
            self.assertEqual(self.titles(self.guest, f"/search?search={text}"), expected, text)
