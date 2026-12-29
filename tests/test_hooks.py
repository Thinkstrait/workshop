import hashlib
import hmac
import json
import re
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.utils import timezone

from hooks.models import Hook, Sent
from hooks.sending import _ready, send_next
from inbox.models import Message
from tests.test_rules import RuleTest

ALL = ["task made", "task changed", "task closed", "comment", "milestone closed", "invoice issued"]


class HookTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "wim", "manager")
        self.join(self.roof, "wim", "manager")
        self.now = timezone.now() + timedelta(hours=1)  # after what the database fills in itself
        self.answers, self.posted = {}, []
        for name, instead in (
            ("django.utils.timezone.now", lambda: self.now),
            ("hooks.sending.post", self.receive),
        ):
            patched = mock.patch(name, instead)
            patched.start()
            self.addCleanup(patched.stop)

    def receive(self, address, body, secret, number):
        """In place of the other system: it answers with what self.answers says for the title"""
        said = json.loads(body)
        self.posted.append(said)
        status = self.answers.get(said.get("task", {}).get("title"), 200)
        return status, "" if status == 200 else "It answered with an error."

    def hook(self, client=None, project="HALL", events=ALL, status=200):
        entries = {"address": "http://localhost:9/x", "hook_project": project, "event": events}
        answer = (client or self.wim).post("/hooks", entries)
        self.assertEqual(answer.status_code, status, self.error(answer))
        return Hook.objects.last() if status == 200 else answer

    def happens(self, function, *args, **more):
        with self.captureOnCommitCallbacks(execute=True):
            result = function(*args, **more)
        connection.run_on_commit.clear()  # as it is after a real transaction
        return result

    def send(self):
        """Sends all that can be sent now. Returns [(event, title)]."""
        self.posted.clear()
        while row := _ready().order_by("pk").first():
            send_next(row.hook_id)
        return [(said["event"], said["task"]["title"]) for said in self.posted if "task" in said]


class EventsTest(HookTest):
    def test_what_happens_is_told(self):
        self.hook()
        task = self.happens(self.new_task, title="Sweep")
        self.assertEqual(self.send(), [("task made", "Sweep")])
        self.happens(self.save, self.wim, task, title="Mop")
        self.assertEqual(self.send(), [("task changed", "Mop")])
        task.refresh_from_db()
        self.happens(self.save, self.wim, task, status="done", percent=100)
        self.assertIn(("task closed", "Mop"), self.send())
        self.happens(self.wim.post, f"/t/{task.pk}/comments", {"comment": "It drips"})
        self.send()
        self.assertEqual([said["event"] for said in self.posted], ["comment"])
        self.assertEqual(self.posted[0]["comment"]["text"], "It drips")
        self.assertEqual(set(self.posted[0]), {"event", "at", "comment"})

    def test_milestone(self):
        self.hook(events=["milestone closed"])
        self.happens(self.wim.post, "/p/HALL/milestones", {"name": "Roof on", "day": "2027-06-01"})
        self.happens(self.wim.post, f"/m/{self.hall.milestones.get().pk}/close")
        self.send()
        self.assertEqual([said["milestone"]["name"] for said in self.posted], ["Roof on"])

    def test_only_what_was_chosen(self):
        self.hook(events=["task closed"])
        self.happens(self.new_task)
        self.assertEqual(self.send(), [])
        self.assertRefused(self.hook(events=[], status=422), "", 422)

    def test_other_projects(self):
        self.hook()
        self.happens(self.new_task, "ROOF")
        self.assertEqual(self.send(), [])
        self.hook(self.admin, project="")
        self.happens(self.new_task, "ROOF", title="Tile")
        self.assertEqual(self.send(), [("task made", "Tile")])

    def test_for_whom(self):
        for client in (self.rita, self.guest):
            self.assertRefused(client.get("/hooks"), "manager", 403)
        self.assertRefused(self.hook(project="", status=422), "", 422)  # everything: administrator
        hook = self.hook()
        self.assertEqual(self.admin.post(f"/hooks/{hook.pk}/remove").status_code, 302)
        self.assertFalse(Hook.objects.exists())

    def test_whoever_manages_no_longer_hears_nothing(self):
        self.hook()
        self.join(self.hall, "wim", "worker")
        self.happens(self.new_task)
        self.assertEqual(self.send(), [])

    def test_what_is_refused_is_not_told(self):
        self.hook()
        self.happens(self.wim.post, "/p/HALL/new-task", {"title": ""})
        self.assertFalse(Sent.objects.exists())

    def test_secret_is_shown_once(self):
        answer = self.wim.post(
            "/hooks", {"address": "http://localhost:9/x", "hook_project": "HALL", "event": ALL}
        )
        secret = re.search(r'data-testid="secret"[^>]*>([^<]+)<', answer.content.decode())[1]
        self.assertEqual(secret, Hook.objects.get().secret)
        self.assertNotContains(self.wim.get("/hooks"), secret)


class SignatureTest(RuleTest):
    def test_over_a_real_line(self):
        import http.server
        import threading

        from hooks.sending import post

        got = []

        class Receiver(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.headers, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(503)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}/x?y=1"
        body = '{"title": "Tür"}'.encode()
        self.assertEqual(post(address, body, "secret", 1)[0], 503)
        server.shutdown()
        server.server_close()
        headers, arrived = got[0]
        self.assertEqual(arrived, body)
        wanted = hmac.new(b"secret", body, hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Signature"], wanted)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(post(address, body, "secret", 1)[0], None)  # nobody is there any more


class AgainTest(HookTest):
    def setUp(self):
        super().setUp()
        self.made = self.hook(events=["task made", "task changed"])

    def row(self):
        return Sent.objects.order_by("pk").first()

    def test_after_1_5_and_30_minutes(self):
        self.answers["Sweep"] = 500
        self.happens(self.new_task, title="Sweep")
        for minutes in (1, 5, 30):
            self.assertEqual(len(self.send()), 1)
            self.assertEqual(self.send(), [])
            self.now += timedelta(minutes=minutes, seconds=-1)
            self.assertEqual(self.send(), [])
            self.now += timedelta(seconds=1)
        self.assertEqual(len(self.send()), 1)
        self.now += timedelta(days=1)
        self.assertEqual(self.send(), [])
        self.assertEqual((self.row().state, self.row().attempts), (Sent.State.GIVEN_UP, 4))
        self.assertContains(self.wim.get(f"/hooks/{self.made.pk}/sent"), ">500<")

    def test_order_for_one_task(self):
        self.answers["Sweep"] = 500
        task = self.happens(self.new_task, title="Sweep")
        self.send()
        self.happens(self.save, self.wim, task, title="Mop")
        self.happens(self.new_task, title="Other")
        self.assertEqual(self.send(), [("task made", "Other")])  # doesn't wait for another task
        self.answers.clear()
        self.now += timedelta(minutes=1)
        self.assertEqual(self.send(), [("task made", "Sweep"), ("task changed", "Mop")])

    def test_switched_off_after_20_failures(self):
        for i in range(20):
            self.answers[f"T{i}"] = 500
            self.happens(self.new_task, title=f"T{i}")
        self.assertEqual(len(self.send()), 20)
        self.made.refresh_from_db()
        self.assertFalse(self.made.is_on)
        self.assertEqual(Message.objects.get(hook=self.made).user.name, "wim")
        self.assertContains(self.wim.get("/inbox"), "switched off")
        self.now += timedelta(minutes=1)
        self.assertEqual(self.send(), [])
        self.answers.clear()
        self.wim.post(f"/hooks/{self.made.pk}/switch")
        self.assertEqual(len(self.send()), 20)

    def test_one_success_counts_from_the_start(self):
        for i in range(20):
            self.answers[f"T{i}"] = 200 if i == 10 else 500
            self.happens(self.new_task, title=f"T{i}")
        self.send()
        self.made.refresh_from_db()
        self.assertTrue(self.made.is_on)
        self.assertEqual(self.made.failures, 9)

    def test_send_again(self):
        self.happens(self.new_task, title="Sweep")
        self.send()
        address = f"/hooks/{self.made.pk}/sent/{self.row().pk}/again"
        page = self.wim.get(f"/hooks/{self.made.pk}/sent").content.decode()
        self.assertIn(address, page)
        self.assertEqual(self.rita.post(address).status_code, 403)
        self.wim.post(address)
        self.assertEqual(self.send(), [("task made", "Sweep")])
