"""Everything about a person: taking it out, and deleting the account. Run: ./test.sh tests.test_privacy"""

import io
import json
import zipfile
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.utils import timezone

from hours.models import Entry, Month, WorkKind
from people.models import Team, User
from privacy.scrub import Scrubber
from tasks.models import Comment, Task

from .test_security import GOOD, SecurityTest


class PrivacyTest(SecurityTest):
    def setUp(self):
        super().setUp()
        self.mia = self.sign_up("Mia Berg")
        self.join(self.hall, "Mia Berg", "worker")
        self.me = self.user("Mia Berg")

    def sign_up(self, name):
        client = Client()
        email = f"{name.lower().replace(' ', '.')}@example.org"
        client.post("/signup", {"name": name, "email": email, "password": GOOD})
        return client

    def database(self):
        """Every text in every table"""
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'"
            )
            for (table,) in cursor.fetchall():
                cursor.execute(f'SELECT * FROM "{table}"')
                for row in cursor.fetchall():
                    yield from (f"{table}: {one}" for one in row if isinstance(one, str))

    def delete(self, client=None, password=GOOD):
        return (client or self.mia).post("/security/delete", {"password_to_delete": password})


class MyDataTest(PrivacyTest):
    def test_everything(self):
        task = self.new_task(title="Paint the door", client=self.mia, assignee=self.me.pk)
        self.mia.post(f"/t/{task.pk}/comments", {"comment": "I have red paint"})
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "Ask @mia berg about it"})
        self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("wim.txt", b"w")})
        self.mia.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("door.txt", b"red")})
        answer = self.mia.get("/security/my-data")
        self.assertEqual(answer["Content-Type"], "application/zip")
        found = zipfile.ZipFile(io.BytesIO(b"".join(answer.streaming_content)))
        self.assertIsNone(found.testzip())
        names = found.namelist()
        read = lambda name: json.loads(found.read(name))
        self.assertEqual(read("account.json")["email"], "mia.berg@example.org")
        self.assertEqual([one["text"] for one in read("comments.json")], ["I have red paint"])
        self.assertEqual([one["text"] for one in read("mentions.json")], ["Ask @mia berg about it"])
        self.assertEqual(set(read("tasks.json")[0]["as"]), {"assignee", "created by"})
        self.assertIn("Signed in", [one["text"] for one in read("protocol.json")])
        files = [name for name in names if name.startswith("files/")]
        self.assertEqual([found.read(name) for name in files], [b"red"])
        everything = b"".join(found.read(name) for name in names).decode()
        self.assertNotIn(self.me.password, everything)
        self.assertEqual(Client().get("/security/my-data").status_code, 302)


class DeletingTest(PrivacyTest):
    def test_the_name_is_gone_everywhere(self):
        task = self.new_task(
            title="Call Mia Berg",
            assignee=self.me.pk,
            description="With @Mia Berg, mia.berg@example.org",
        )
        self.mia.post(f"/t/{task.pk}/comments", {"comment": "Mine"})
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "@Mia Berg: MIA BERG's idea"})
        done = self.new_task(title="Done", assignee=self.me.pk)
        self.save(self.wim, done, status="done")
        gone = self.new_task(title="For the bin, Mia Berg", assignee=self.me.pk)
        self.rita.post(f"/t/{gone.pk}/delete")
        self.wim.post("/p/HALL/new-page", {"title": "Mia Berg", "text": "[[Mia Berg]]"})
        self.mia.post("/table", {})
        new = f"former member {self.me.pk}"
        self.assertRefused(self.delete(password="wrong"), "password is wrong", 422)
        self.assertRedirects(self.delete(), "/login")
        left = [
            text
            for text in self.database()
            if "mia" in text.casefold() and "berg" in text.casefold()
        ]
        self.assertEqual(left, [])
        page = self.wim.get(f"/t/{task.pk}").content.decode()
        self.assertIn(f"Call {new}", page)
        self.assertIn(f"@{new}: {new}&#x27;s idea", page.replace("'", "&#x27;"))
        task, done = Task.objects.get(pk=task.pk), Task.objects.get(pk=done.pk)
        self.assertIsNone(task.assignee)
        self.assertEqual(done.assignee.name, new)
        self.assertEqual(Comment.objects.get(text="Mine").author.name, new)
        change = task.changes.filter(field="assignee").last()
        self.assertEqual((change.old, change.new), (new, ""))
        self.assertFalse(self.signed_in(self.mia))
        self.assertRefused(
            Client().post("/login", {"email": "mia.berg@example.org", "password": GOOD}),
            "is wrong",
            422,
        )
        self.assertNotIn(new, self.admin.get("/people").content.decode())
        self.rita.post(f"/p/HALL/task-bin/{gone.pk}/bring-back")
        # In German it is another word.
        page = self.wim.get(f"/t/{task.pk}", headers={"accept-language": "de"}).content.decode()
        self.assertIn(
            f">ehemaliges Mitglied {self.me.pk}<", page.replace("<b>", "").replace("</b>", "")
        )
        # The address is free again.
        self.assertEqual(self.sign_up("Mia Berg").get("/my-tasks").status_code, 200)

    def test_when_it_is_not_possible(self):
        self.join(self.hall, "rita", "worker")
        self.join(self.hall, "Mia Berg", "manager")
        self.assertRefused(self.delete(), "only manager of an open project: HALL", 422)
        self.join(self.hall, "rita", "manager")
        task = self.new_task()
        self.mia.post(
            f"/t/{task.pk}/hours",
            {"day": "2026-11-05", "time": "2", "work_kind": WorkKind.objects.first().pk},
        )
        self.assertRefused(self.delete(), "haven&#x27;t been approved: November 2026", 422)
        answer = self.admin.post(f"/people/{self.me.pk}/delete")
        self.assertRefused(answer, "haven&#x27;t been approved: November 2026", 422)
        now = timezone.now()
        Month.objects.create(
            user=self.me, first=date(2026, 11, 1), handed_in_at=now, approved_at=now
        )
        self.assertRedirects(self.admin.post(f"/people/{self.me.pk}/delete"), "/people")
        self.assertEqual(Entry.objects.filter(user=self.me).count(), 1)
        admin = self.user("admin")
        self.assertRefused(
            self.admin.post(f"/people/{admin.pk}/delete"),
            "administrator can&#x27;t be deleted",
            422,
        )
        self.assertEqual(self.wim.post(f"/people/{admin.pk}/delete").status_code, 403)

    def test_team_gets_another_lead(self):
        team = Team.objects.create(name="Mia Berg and friends", lead=self.me)
        team.people.add(self.me, self.user("wim"))
        self.delete()
        team.refresh_from_db()
        self.assertEqual(
            (team.lead, team.name), (self.user("wim"), f"former member {self.me.pk} and friends")
        )
        self.assertEqual(list(team.people.all()), [self.user("wim")])


class ScrubTest(PrivacyTest):
    def test_only_this_person(self):
        self.sign_up("Mia Berg Olsen")
        rose = User.objects.create(name="Rose", email="rose@example.org")
        ann = User.objects.create(name="Ann Lee", email="ann@example.org")
        User.objects.create(name="Ann Lee", email="ann2@example.org")
        one = lambda person, text: Scrubber([person], lambda who: "X").text(text)
        for person, text, new in (
            (self.me, "Mia Berg, mia  berg and MIA BERG", "X, X and X"),
            (self.me, "@Mia Berg Olsen and @Mia Berg", "@Mia Berg Olsen and @X"),
            (self.me, "Mia Bergers, Mia, Berg", "Mia Bergers, Mia, Berg"),
            (self.me, "Mia Bergs Bohrer", "Xs Bohrer"),
            (self.me, "Mia Berg (mia.berg@example.org)", "X"),
            (
                self.me,
                "<mia.berg@example.org>, amia.berg@example.org",
                "<X>, amia.berg@example.org",
            ),
            (self.me, "_@Mia Berg_", "_@X_"),
            (rose, "The rose is for Rose and @rose, ROSE", "The rose is for X and @X, X"),
            (
                ann,
                "Ann Lee, Ann Lee (ann@example.org), Ann Lee (ann2@example.org)",
                "Ann Lee, X, Ann Lee (ann2@example.org)",
            ),
        ):
            with self.subTest(text):
                self.assertEqual(one(person, text), new)
