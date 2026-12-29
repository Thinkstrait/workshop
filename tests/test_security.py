"""Signing in, passwords, the second step, sessions and the protocol. Run: ./test.sh tests.test_security"""

import json
import re
from datetime import timedelta

from django.conf import settings
from django.test import Client
from django.utils import timezone

from people import second_step
from people.models import PasswordLink, SignIn, User
from protocol import book

from .test_rules import RuleTest

GOOD = "long enough"
NEW = "another secret 7"


class SecurityTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "rita", "manager")

    def sign_in(self, name="wim", password=GOOD, client=None):
        client = client or Client(
            headers={"user-agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"}
        )
        return client, client.post("/login", {"email": f"{name}@example.org", "password": password})

    def signed_in(self, client):
        return client.get("/my-tasks").status_code == 200

    def texts(self, client, address, name):
        page = client.get(address).content.decode()
        return re.findall(rf'data-testid="{name}"[^>]*>(.*?)</', page, re.DOTALL)

    def on_page(self, answer, name):
        return re.findall(rf'data-testid="{name}"[^>]*>(.*?)</', answer.content.decode(), re.DOTALL)

    def switch_on(self, client):
        """Returns the secret and the spare codes."""
        self.assertRedirects(client.post("/security/second-step"), "/security/second-step")
        page = client.get("/security/second-step").content.decode()
        secret = re.search(r'data-testid="secret">([A-Z2-7]+)<', page)[1]
        self.assertIn('data-testid="qr" src="data:image/png;base64,', page)
        answer = client.post("/security/second-step", {"code": self.code(secret)})
        self.assertEqual(answer.status_code, 200, self.error(answer))
        return secret, self.on_page(answer, "spare-code")

    def code(self, secret, later=0):
        return second_step.code_at(secret, int(timezone.now().timestamp()) // 30 + later)


class PasswordTest(SecurityTest):
    def test_which_are_good_enough(self):
        for name, email, password, reason in (
            ("Zoe", "zoe@example.org", "too short", "at least 10"),
            ("Zoe", "zoe@example.org", "1234567890", "most common"),
            ("Zoe", "zoe@example.org", "Basketball", "most common"),
            ("Zoe", "zoe@example.org", "I am ZOE 4711", "your name"),
            ("Anna Lee Berg", "alb@example.org", "in the berg 4711", "your name"),
            ("Anna Lee", "x@example.org", "with annalee 4711", "your name"),
            ("Zoe", "gutter.queen@example.org", "the queen 4711", "e-mail"),
            ("Zoe", "z@example.org", "say z@example.org", "e-mail"),
        ):
            answer = Client().post("/signup", {"name": name, "email": email, "password": password})
            self.assertRefused(answer, reason, 422)
        self.assertFalse(User.objects.filter(name="Zoe").exists())
        answer = Client().post(
            "/signup", {"name": "Al B", "email": "a@example.org", "password": "always been fine"}
        )
        self.assertEqual(answer.status_code, 302)

    def test_old_ones_still_work(self):
        self.user("wim").set_password("short")
        user = self.user("wim")
        user.set_password("short")
        user.save()
        client, _ = self.sign_in(password="short")
        self.assertTrue(self.signed_in(client))

    def test_change(self):
        other, _ = self.sign_in()
        change = lambda old, new: self.wim.post(
            "/security/password", {"old_password": old, "new_password": new}
        )
        self.assertRefused(change("wrong", NEW), "password is wrong", 422)
        self.assertRefused(change(GOOD, "wim is the best"), "your name", 422)
        self.assertTrue(self.signed_in(other))
        self.assertRedirects(change(GOOD, NEW), "/security")
        self.assertTrue(self.signed_in(self.wim))
        self.assertFalse(self.signed_in(other))
        self.assertFalse(self.signed_in(self.sign_in()[0]))
        self.assertTrue(self.signed_in(self.sign_in(password=NEW)[0]))

    def test_link(self):
        wim = self.user("wim")
        self.assertEqual(self.wim.post(f"/people/{wim.pk}/password-link").status_code, 403)
        links = []
        for _ in range(2):
            self.assertRedirects(
                self.admin.post(f"/people/{wim.pk}/password-link"),
                "/people",
                fetch_redirect_response=False,
            )
            links += self.texts(self.admin, "/people", "link")
        self.assertEqual(self.texts(self.admin, "/people", "link"), [])  # only shown once
        old, link = (link.removeprefix("http://testserver") for link in links)
        self.assertEqual(Client().get(old).status_code, 410)
        self.assertEqual(Client().get(link).status_code, 200)
        self.assertRefused(Client().post(link, {"new_password": "short"}), "at least 10", 422)
        self.assertRedirects(Client().post(link, {"new_password": NEW}), "/login")
        self.assertFalse(self.signed_in(self.wim))
        self.assertTrue(self.signed_in(self.sign_in(password=NEW)[0]))
        self.assertEqual(Client().post(link, {"new_password": GOOD}).status_code, 410)

    def test_link_of_yesterday(self):
        self.admin.post(f"/people/{self.user('wim').pk}/password-link")
        link = self.texts(self.admin, "/people", "link")[0].removeprefix("http://testserver")
        PasswordLink.objects.update(until=timezone.now())
        self.assertEqual(Client().post(link, {"new_password": NEW}).status_code, 410)


class LockingTest(SecurityTest):
    def test_after_five_in_a_row(self):
        for _ in range(4):
            self.assertRefused(
                self.sign_in(password="wrong")[1], "address or the password is wrong", 422
            )
        self.assertTrue(self.signed_in(self.sign_in()[0]))  # begins again
        for _ in range(4):
            self.sign_in(password="wrong")
        self.assertRefused(self.sign_in(password="wrong")[1], "is locked until", 422)
        self.assertRefused(self.sign_in()[1], "is locked until", 422)
        self.assertTrue(self.signed_in(self.wim))  # whoever is in stays in
        page = self.wim.get("/inbox").content.decode()
        self.assertIn("5 wrong tries in a row", page)
        self.assertIn('data-testid="reason">my account<', page)
        User.objects.filter(name="wim").update(locked_until=timezone.now())
        self.assertTrue(self.signed_in(self.sign_in()[0]))

    def test_also_with_a_confirmation(self):
        for _ in range(5):
            self.wim.post("/security/password", {"old_password": "wrong", "new_password": NEW})
        answer = self.wim.post("/security/password", {"old_password": GOOD, "new_password": NEW})
        self.assertRefused(answer, "is locked until", 422)

    def test_a_link_opens_it(self):
        for _ in range(5):
            self.sign_in(password="wrong")
        self.admin.post(f"/people/{self.user('wim').pk}/password-link")
        link = self.texts(self.admin, "/people", "link")[0].removeprefix("http://testserver")
        Client().post(link, {"new_password": NEW})
        self.assertTrue(self.signed_in(self.sign_in(password=NEW)[0]))

    def test_unknown_address(self):
        for _ in range(7):
            answer = self.sign_in("nobody", "wrong")[1]
            self.assertRefused(answer, "address or the password is wrong", 422)


class SecondStepTest(SecurityTest):
    def test_as_others_calculate_it(self):
        # From RFC 6238, with SHA-1
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # the public example of RFC 6238, gitleaks:allow
        for moment, code in ((59, "287082"), (1111111109, "081804"), (20000000000, "353130")):
            self.assertEqual(second_step.code_at(secret, moment // 30), code)

    def test_signing_in(self):
        secret, spare = self.switch_on(self.wim)
        self.assertEqual(len(set(spare)), 8)
        client, answer = self.sign_in()
        self.assertRedirects(answer, "/login/code")
        self.assertFalse(self.signed_in(client))
        send = lambda code, client=client: client.post("/login/code", {"code": code})
        self.assertRefused(send(self.code(secret)), "used already", 422)  # when it was switched on
        code = self.code(secret, 1)
        self.assertRedirects(send(code), "/my-tasks")
        self.assertTrue(self.signed_in(client))
        other, _ = self.sign_in()
        self.assertRefused(send(code, other), "used already", 422)
        self.assertRedirects(send(spare[3].upper(), other), "/my-tasks")
        third, _ = self.sign_in()
        self.assertRefused(send(spare[3], third), "used already", 422)
        self.assertRedirects(send(spare[0].replace("-", ""), third), "/my-tasks")

    def test_only_with_a_right_code(self):
        self.assertRedirects(self.wim.get("/security/second-step"), "/security")
        self.wim.post("/security/second-step")
        self.assertRefused(
            self.wim.post("/security/second-step", {"code": "000"}), "This code", 422
        )
        self.assertEqual(self.user("wim").second_step, "")
        self.assertEqual(Client().get("/login/code").status_code, 302)

    def test_guessing_locks(self):
        self.switch_on(self.wim)
        client, _ = self.sign_in()
        for _ in range(4):
            client.post("/login/code", {"code": "000000"})
        client.post("/login", {"email": "wim@example.org", "password": GOOD})  # doesn't begin again
        self.assertRefused(client.post("/login/code", {"code": "000000"}), "is locked until", 422)
        self.assertRefused(self.sign_in()[1], "is locked until", 422)

    def test_switching_off(self):
        self.switch_on(self.wim)
        stop = lambda password: self.wim.post("/security/stop-second-step", {"password": password})
        self.assertRefused(stop("wrong"), "password is wrong", 422)
        self.assertRedirects(stop(GOOD), "/security")
        self.assertTrue(self.signed_in(self.sign_in()[0]))
        self.switch_on(self.wim)
        pk = self.user("wim").pk
        self.assertEqual(self.rita.post(f"/people/{pk}/stop-second-step").status_code, 403)
        self.admin.post(f"/people/{pk}/stop-second-step")
        self.assertTrue(self.signed_in(self.sign_in()[0]))

    def test_demanded_from_managers(self):
        demand = lambda value, client=self.admin: (
            client.post("/people/demand-second-step", {"demand-second-step": value}).status_code
        )
        self.assertEqual((demand("1", self.wim), demand("1")), (403, 204))
        self.assertIn(
            "checked",
            re.search(
                r'<input[^>]*demand-second-step"[^>]*>', self.admin.get("/people").content.decode()
            )[0],
        )
        for address in ("/my-tasks", "/p/HALL", "/", "/inbox", "/keys", "/nonsense"):
            self.assertRedirects(self.rita.get(address), "/security")
        self.assertRedirects(self.rita.post("/p/HALL/new-task", {"title": "x"}), "/security")
        self.assertTrue(self.signed_in(self.wim))
        self.switch_on(self.rita)
        self.assertTrue(self.signed_in(self.rita))
        self.join(self.hall, "wim", "manager")
        self.assertFalse(self.signed_in(self.wim))
        demand("0")
        self.assertTrue(self.signed_in(self.wim))


class SessionTest(SecurityTest):
    def test_list_and_end(self):
        other, _ = self.sign_in()
        self.assertEqual(
            len(
                re.findall('data-testid="session-row"', self.wim.get("/security").content.decode())
            ),
            2,
        )
        found = SignIn.objects.get(user=self.user("wim"), session_key=other.session.session_key)
        self.assertContains(self.wim.get("/security"), "Firefox, Linux")
        self.assertEqual(self.rita.post(f"/security/sessions/{found.pk}/end").status_code, 404)
        self.assertRedirects(self.wim.post(f"/security/sessions/{found.pk}/end"), "/security")
        self.assertFalse(self.signed_in(other))
        self.assertTrue(self.signed_in(self.wim))
        own = SignIn.objects.get(user=self.user("wim"))
        self.assertRedirects(self.wim.post(f"/security/sessions/{own.pk}/end"), "/login")
        self.assertFalse(self.signed_in(self.wim))

    def test_last_used(self):
        SignIn.objects.update(last_used=timezone.now() - timedelta(days=1))
        self.wim.get("/my-tasks")
        used = SignIn.objects.get(user=self.user("wim")).last_used
        self.assertLess(timezone.now() - used, timedelta(minutes=1))

    def test_signing_out(self):
        self.wim.post("/logout")
        self.assertFalse(SignIn.objects.filter(user=self.user("wim")).exists())


class ProtocolTest(SecurityTest):
    def rows(self, **query):
        page = self.admin.get("/protocol", query).content.decode()
        rows = re.findall(r'data-testid="protocol-row">(.*?)</tr>', page, re.DOTALL)
        return [" ".join(re.sub("<[^>]+>", " ", row).split()) for row in rows]

    def check(self):
        answer = self.admin.post("/protocol/check")
        return self.on_page(answer, "protocol-result")[0]

    def test_what_is_in_it(self):
        self.sign_in(password="wrong")
        self.sign_in()
        self.assertIn("wim failed Wrong password when signing in", self.rows()[1])
        self.assertIn("wim signed in Signed in", self.rows()[0])
        self.assertEqual(len(self.rows(filter_kind="failed")), 1)
        self.assertEqual(self.rows(filter_kind="failed", filter_person="rita"), [])
        self.assertEqual(len(self.rows(filter_kind="failed", filter_person="WIM@example")), 1)
        self.assertEqual(self.rows(filter_day="2020-01-01"), [])
        self.assertTrue(self.rows(filter_day=timezone.localdate().isoformat()))
        self.assertEqual(self.wim.get("/protocol").status_code, 403)
        self.assertEqual(self.wim.post("/protocol/check").status_code, 403)

    def test_no_names_in_the_file(self):
        self.admin.post(f"/people/{self.user('wim').pk}/password-link")
        self.sign_in("somebody.unknown", "wrong")
        text = settings.PROTOCOL.read_text()
        for name in ("wim", "somebody"):
            self.assertNotIn(name, text)
        self.assertEqual(
            [json.loads(line)["n"] for line in text.splitlines()],
            list(range(1, len(text.splitlines()) + 1)),
        )

    def test_changes_by_hand(self):
        for _ in range(3):
            self.sign_in(password="wrong")
        self.assertEqual(self.check(), "right")
        good = settings.PROTOCOL.read_bytes()
        lines = good.splitlines(keepends=True)
        count = len(lines)
        for name, changed, first in (
            ("changed", [*lines[:4], lines[4].replace(b'"n"', b'"N"'), *lines[5:]], 5),
            ("a space", [lines[0], lines[1].replace(b"}\n", b"} \n"), *lines[2:]], 2),
            ("removed", [*lines[:2], *lines[3:]], 3),
            ("the end is missing", lines[:-1], count),
            ("half of the last one", [*lines[:-1], lines[-1][:40]], count),
            ("all of it", [], 1),
            ("one more", [*lines, lines[-1]], count + 1),
            ("an empty line", [*lines, b"\n"], count + 1),
            ("in between", [lines[0], b"nonsense\n", *lines[1:]], 2),
            ("moved", [lines[1], lines[0], *lines[2:]], 1),
        ):
            with self.subTest(name):
                settings.PROTOCOL.write_bytes(b"".join(changed))
                self.assertEqual(self.check(), str(first))
                self.assertEqual(self.admin.get("/protocol").status_code, 200)
                self.sign_in()  # what comes later can't hide it
                self.assertEqual(self.check(), str(first))
                settings.PROTOCOL.write_bytes(good)
                book.Chain.objects.update(
                    count=count,
                    size=len(good),
                    seal=re.search(rb'"seal": "(\w+)"', lines[-1])[1].decode(),
                )
        self.assertEqual(self.check(), "right")

    def test_stopped_in_the_middle(self):
        """The computer stopped after writing the file, but before the database knew of it."""
        book.write_down()
        before = book.Chain.objects.get()
        self.sign_in(password="wrong")
        after = settings.PROTOCOL.read_bytes()
        line = json.loads(after.splitlines()[-1])
        for written in (after, after[:-30], after[: before.size]):
            settings.PROTOCOL.write_bytes(written)
            book.Chain.objects.update(count=before.count, size=before.size, seal=before.seal)
            book.Pending.objects.create(
                at=line["at"],
                kind=line["kind"],
                person=line["person"],
                about={"text": line["text"], "with": line["with"]},
            )
            self.assertEqual(self.check(), "right")
            self.assertEqual(settings.PROTOCOL.read_bytes(), after)

    def after(self, kind, client, address, **fields):
        """What stands in the protocol about a change or a look"""
        answer = (
            client.post(address, fields) if fields or address.endswith("/") else client.get(address)
        )
        self.assertIn(answer.status_code, (200, 204, 302), answer.streaming or self.error(answer))
        return [row.partition(f" {kind} ")[2] for row in self.rows(filter_kind=kind)][0]

    def test_changes(self):
        rita = self.user("rita").pk
        for kind, client, address, fields, text in (
            ("rights", self.rita, "/p/HALL/members", {"email": "wim@example.org", "role": "manager"},
             "wim is now manager in HALL, before that worker"),
            ("rights", self.admin, "/teams", {"name": "Masons", "lead": rita}, "rita belongs to the team Masons now"),
            ("rights", self.rita, "/p/HALL/members/teams", {"team": 1, "team_role": "worker"}, "The team Masons is now worker in HALL"),
            ("rights", self.wim, "/keys", {"name": "Of wim", "may_write": "on"}, "of wim can read and write"),
            ("rates", self.admin, "/rates", {"person": rita, "rate": "80", "valid_from": "2027-01-01"},
             "The rate of rita for all projects from 2027-01-01 on is 80.00"),
            ("rates", self.admin, "/rates", {"person": rita, "rate": "90", "valid_from": "2027-01-01"},
             "2027-01-01 on is 90.00, before that 80.00"),
            ("settings", self.admin, "/types", {"name": "Fault", "german_name": "Mangel"}, "Type “Fault”: new"),
            ("settings", self.admin, "/limits", {"file_limit": "5", "project_limit": "50"}, "Files can have 5 MB, and all of a project 50 MB"),
            ("settings", self.admin, "/holidays", {"day": "2027-05-17", "name": "Whit Monday"}, "Holiday “2027-05-17”: new"),
            ("settings", self.admin, f"/people/{rita}/holidays", {"holidays_per_year": "28"}, "rita has 28 days of holiday a year"),
            ("settings", self.admin, "/people/demand-second-step", {"demand-second-step": "1"}, "Managers need the second step now"),
        ):  # fmt: skip
            with self.subTest(text):
                self.assertIn(text, self.after(kind, client, address, **fields))
        for name in ("wim", "rita", "Masons"):
            self.assertNotIn(name, settings.PROTOCOL.read_text())

    def test_the_same_again_is_no_change(self):
        fields = {"email": "wim@example.org", "role": "worker"}
        before = self.rows(filter_kind="rights")
        self.rita.post("/p/HALL/members", fields)
        self.assertEqual(self.rows(filter_kind="rights"), before)

    def test_looks(self):
        wim, kind = self.user("wim").pk, "personal data"
        for client, address, text in (
            (self.admin, "/people", "Looked at the list of all people"),
            (self.admin, f"/months?person={wim}", "Looked at the months of wim"),
            (self.admin, "/rates", "Looked at the rates of all people"),
            (self.rita, "/hours", "Looked at the hours of others"),
            (self.rita, "/hours.csv", "Loaded the hours of others as a CSV file"),
            (self.wim, "/tasks.csv", "Loaded a list of tasks as a CSV file"),
            (self.rita, "/p/HALL/take-out/zip", "Took out the project HALL as a ZIP file"),
            (self.wim, "/security/my-data", "Loaded all data about wim"),
        ):
            with self.subTest(address):
                self.assertEqual(self.after(kind, client, address), text)
        count = len(self.rows(filter_kind=kind))
        self.wim.get("/hours")
        self.wim.get(f"/months?person={self.user('rita').pk}")  # refused
        self.assertEqual(len(self.rows(filter_kind=kind)), count)
