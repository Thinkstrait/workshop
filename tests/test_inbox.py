"""Messages: who gets one and why, settings, reminders, the daily work, standing in.
Run: ./test.sh

May 2027: the 14th is a Friday, the 17th a Monday."""

import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

import inbox.daily
from inbox.models import DailyRun, Message
from meetings.models import Meeting
from projects.models import Holiday, Membership, Project
from tasks.models import Comment, Task

from .test_structure import StructureTest, day


class InboxTest(StructureTest):
    """mara manages the hall, wim and olaf work there; only they are in the roof, which is hidden.
    guest is in no project. Today is Friday, 2027-05-14."""

    now = datetime(2027, 5, 14, 12, tzinfo=UTC)

    def setUp(self):
        patched = patch("django.utils.timezone.now", lambda: self.now)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()
        self.mara, self.olaf = self.sign_up("mara"), self.sign_up("olaf")
        self.join(self.hall, "mara", "manager")
        self.join(self.hall, "olaf", "worker")
        self.join(self.roof, "olaf", "worker")
        self.join(self.roof, "mara", "manager")
        Membership.objects.filter(project=self.roof, user=self.user("rita")).delete()

    def rows(self, client, **filters):
        """[(reason, title, all of its text)], as they stand in the inbox"""
        page = client.get("/inbox", filters).content.decode()
        found = re.findall(r'<article[^>]*data-testid="message-row".*?</article>', page, re.DOTALL)
        return [
            (self.part(row, "reason"), self.part(row, "open"), self.plain(row)) for row in found
        ]

    def plain(self, html):
        return " ".join(unescape(re.sub("<[^>]+>", " ", html)).split())

    def part(self, html, testid):
        found = re.search(rf'<(\w+)[^>]*data-testid="{testid}"[^>]*>(.*?)</\1>', html, re.DOTALL)
        return found and self.plain(found[2])

    def reasons(self, client, **filters):
        return [reason for reason, _, _ in self.rows(client, **filters)]

    def unread(self, client, address="/projects"):
        return int(self.on_page(address, "unread-count", client)[0])

    def clear(self):
        Message.objects.all().delete()

    def give(self, name="wim", client=None, **fields):
        """A new task for somebody, about which they have no message any more"""
        task = self.new_task(client=client or self.mara, assignee=self.user(name).pk, **fields)
        self.clear()
        return task

    def comment(self, task, text, client=None):
        answer = (client or self.mara).post(f"/t/{task.pk}/comments", {"comment": text})
        self.assertEqual(answer.status_code, 302)
        return self.problems(task, client or self.mara)

    def problems(self, task, client):
        return self.on_page(f"/t/{task.pk}", "mention-problem", client)

    def post(self, client, address, **fields):
        answer = client.post(address, fields)
        self.assertIn(answer.status_code, (204, 302), self.error(answer))

    def daily(self, on):
        answer = self.admin.get(f"/daily?day={on}")
        self.assertEqual(answer.status_code, 200, self.error(answer))

    def later(self, **time):
        self.now += timedelta(**time)


class ReasonTest(InboxTest):
    def test_given(self):
        task = self.new_task(client=self.mara, title="Gutter", assignee=self.user("wim").pk)
        ((reason, title, text),) = self.rows(self.wim)
        self.assertEqual((reason, title), ("given to me", "Gutter"))
        self.assertIn("mara", text)
        self.assertEqual([self.unread(c) for c in (self.wim, self.mara, self.olaf)], [1, 0, 0])
        self.change(task, self.mara, assignee=self.user("olaf").pk)
        self.assertEqual(self.reasons(self.olaf), ["given to me"])

    def test_nothing_about_what_i_did(self):
        task = self.new_task(assignee=self.user("wim").pk, description="@wim")
        self.change(task, status="waiting", priority="high")
        self.comment(task, "For me: @wim", self.wim)
        self.assertEqual(Message.objects.count(), 0)

    def test_watching(self):
        task = self.new_task()
        for client in (self.rita, self.guest):
            self.post(client, f"/t/{task.pk}/watch")
        self.change(task, self.mara, title="Other", description="x", percent="20", estimate="3")
        self.assertEqual(Message.objects.count(), 0)
        for fields in (
            {"status": "waiting"}, {"start": day(18)}, {"due": day(20)}, {"priority": "high"},
            {"assignee": self.user("olaf").pk},
        ):  # fmt: skip
            self.change(task, self.mara, **fields)
            for client in (self.wim, self.rita, self.guest):
                self.assertEqual(self.reasons(client), ["watched"], fields)
            self.clear()
        self.comment(task, "Look at this")
        self.assertIn("Look at this", self.rows(self.guest)[0][2])
        self.assertEqual(self.reasons(self.olaf), ["watched"])  # with the task he watches it, too
        self.post(self.guest, f"/t/{task.pk}/unwatch")
        self.comment(task, "And this")
        self.assertEqual([len(self.rows(c)) for c in (self.rita, self.guest)], [2, 1])

    def test_days_that_follow(self):
        first = self.new_task(client=self.mara, start=day(17), due=day(18))
        second = self.new_task(start=day(19), due=day(20))
        top = self.new_task(client=self.olaf)
        self.change(second, parent=top.pk)
        self.linked(second, "follows", first, client=self.mara)
        self.clear()
        self.change(first, self.mara, due=day(25))
        self.assertEqual(self.reasons(self.wim), ["watched"])
        self.assertIn("2027-05-20 → 2027-05-27", self.rows(self.wim)[0][2])
        self.assertEqual([title for _, title, _ in self.rows(self.olaf)], ["Clean the gutter"])
        self.assertEqual(self.rows(self.mara), [])

    def test_closed_by_the_system(self):
        """The task above goes on by itself, but it was somebody who has caused that."""
        top = self.new_task(client=self.mara, assignee=self.user("wim").pk)
        sub = self.new_task(parent=top.pk)
        self.change(sub, status="done", percent="100")
        self.change(top, status="done")
        self.clear()
        self.change(sub, status="in progress")
        self.assertIn("done → in progress", self.rows(self.mara)[0][2])
        self.assertEqual(self.rows(self.wim), [])

    def test_the_most_important_reason(self):
        task = self.new_task()
        self.clear()
        self.change(
            task, self.mara, assignee=self.user("olaf").pk, status="waiting",
            description="@wim and @olaf", step_comment="Now @olaf",
        )  # fmt: skip
        self.assertEqual(self.reasons(self.olaf), ["mentioned"])
        self.assertEqual(self.reasons(self.wim), ["mentioned"])
        self.clear()
        self.change(task, self.mara, assignee=self.user("wim").pk, priority="low")
        self.assertEqual(self.reasons(self.wim), ["given to me"])
        self.assertEqual(self.reasons(self.olaf), ["watched"])

    def test_the_next_reason_if_the_first_is_not_wanted(self):
        self.post(self.olaf, "/inbox-settings/wanted/MENTIONED", wanted="0")
        self.new_task(client=self.mara, assignee=self.user("olaf").pk, description="@olaf")
        self.assertEqual(self.reasons(self.olaf), ["given to me"])

    def test_changes_come_together(self):
        task = self.give()
        self.change(task, self.mara, status="waiting")
        self.later(minutes=5)
        self.change(task, self.mara, priority="high", status="in progress")
        ((_, _, text),) = self.rows(self.wim)
        self.assertIn("Status: new → in progress", text)
        self.assertIn("Priority: normal → high", text)
        self.change(task, self.olaf, priority="low")  # somebody else
        self.assertEqual(len(self.rows(self.wim)), 2)
        self.later(minutes=6)  # more than ten since the first
        self.change(task, self.mara, priority="urgent")
        self.assertEqual(len(self.rows(self.wim)), 3)
        self.post(self.wim, "/inbox/read")
        self.change(task, self.mara, priority="normal")  # that one was read
        self.assertEqual(len(self.rows(self.wim)), 4)
        self.assertEqual(self.unread(self.wim), 1)

    def test_the_reason_grows_with_the_changes(self):
        task = self.new_task()
        self.change(task, self.mara, status="waiting")
        self.change(task, self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.reasons(self.wim), ["given to me"])
        self.change(task, self.mara, assignee="")
        self.assertEqual(self.reasons(self.wim), ["watched"])

    def test_comments_stay_apart(self):
        task = self.give()
        self.comment(task, "One")
        self.comment(task, "Two")
        self.assertEqual(len(self.rows(self.wim)), 2)

    def test_new_member(self):
        self.post(self.admin, "/p/ROOF/members", email="rita@example.org", role="reader")
        self.assertEqual([row[:2] for row in self.rows(self.rita)], [("new project", "Roof")])
        self.post(self.admin, "/p/ROOF/members", email="rita@example.org", role="worker")
        self.assertEqual(len(self.rows(self.rita)), 1)
        self.post(self.admin, "/p/ROOF/members", email="admin@example.org", role="worker")
        self.assertEqual(self.rows(self.admin), [])


class WaitingTest(InboxTest):
    def test_hours(self):
        task = self.give()
        self.post(self.wim, f"/t/{task.pk}/hours", day=day(3), time="2", work_kind="1")
        self.join(self.roof, "rita", "manager")  # no hours of wim there
        self.post(self.wim, "/months/2027-05/hand-in")
        ((reason, title, text),) = self.rows(self.mara)
        self.assertEqual((reason, title), ("waiting for me", "Hours of wim in May 2027"))
        self.assertEqual([self.rows(c) for c in (self.wim, self.olaf, self.rita)], [[], [], []])
        self.assertEqual(self.reasons(self.admin), ["waiting for me"])
        number = Message.objects.get(user=self.user("mara")).pk
        self.assertRedirects(self.mara.get(f"/inbox/{number}/open"), "/approve")
        self.assertEqual(self.unread(self.mara), 0)
        self.join(self.hall, "mara", "worker")
        self.assertEqual(self.rows(self.mara), [])

    def upload(self, client):
        file = SimpleUploadedFile("a.pdf", b"a")
        self.post(client, "/p/HALL/documents/files", title="Plan", kind="drawing", file=file)

    def test_document(self):
        self.join(self.hall, "olaf", "manager")
        self.upload(self.olaf)
        self.post(self.wim, "/d/1/hand-in", seen="1 draft")
        self.assertEqual([row[:2] for row in self.rows(self.mara)], [("waiting for me", "Plan")])
        # olaf has uploaded it, so it isn't up to him; the others can't release anything.
        self.assertEqual([self.rows(c) for c in (self.wim, self.olaf, self.rita)], [[], [], []])
        self.post(self.mara, "/d/1/delete")
        self.assertEqual((self.rows(self.mara), self.unread(self.mara)), ([], 0))

    def test_minutes(self):
        people = [self.user(name).pk for name in ("mara", "wim", "olaf", "rita")]
        self.post(
            self.wim, "/p/HALL/meetings",
            title="Site", day=day(14), begin="9:00", minutes="60", repeat="none", person=people,
        )  # fmt: skip
        meeting = Meeting.objects.get()
        olaf = meeting.participants.get(user=self.user("olaf"))
        self.assertEqual(Message.objects.count(), 0)
        self.post(self.wim, f"/meeting/{meeting.pk}/close")
        for client in (self.mara, self.olaf, self.rita):
            self.assertEqual([r[:2] for r in self.rows(client)], [("waiting for me", "Site, 2027-05-14")])  # fmt: skip
        self.assertEqual(self.rows(self.wim), [])
        # Closed again, and now it is known who was there
        self.post(self.mara, f"/meeting/{meeting.pk}/reopen", reopen_reason="x")
        self.post(self.mara, f"/meeting/{meeting.pk}/people/{olaf.pk}", **{"was-there": "1"})
        self.clear()
        self.post(self.wim, f"/meeting/{meeting.pk}/close")
        self.assertEqual([len(self.rows(c)) for c in (self.mara, self.olaf)], [0, 1])


class MentionTest(InboxTest):
    def names(self, *names):
        for name in names:
            User = type(self.user("wim"))
            User.objects.create(name=name, email=f"{name.replace(' ', '')}@example.org".lower())

    def told(self):
        return sorted(
            Message.objects.filter(reason="mentioned").values_list("user__name", flat=True)
        )

    def test_in_all_texts(self):
        task = self.new_task(client=self.mara, description="Ask @Olaf, please.")
        self.assertEqual(self.reasons(self.olaf), ["mentioned"])
        self.clear()
        self.change(task, self.mara, description="Ask @Olaf or @wim, please.")
        self.assertEqual(self.told(), ["wim"])  # olaf was in it before
        self.clear()
        self.comment(task, "@olaf: look")
        self.assertIn("@olaf: look", self.rows(self.olaf)[0][2])
        self.clear()
        address = f"/t/{task.pk}/comments/{Comment.objects.get().pk}"
        self.post(self.mara, address, comment_text="@olaf and @wim: look")
        self.assertEqual(self.told(), ["wim"])

    def test_who_cannot_see_it(self):
        task = self.new_task("ROOF", self.mara)
        self.assertIn("guest", self.comment(task, "@guest and @olaf")[0])
        self.assertEqual(self.told(), ["olaf"])
        self.assertEqual(self.problems(task, self.mara), [])  # said once
        answer = self.mara.post("/p/ROOF/new-task", {
            "title": "x", "type": "Task", "priority": "normal", "description": "@rita",
        })  # fmt: skip
        self.assertIn("rita", self.on_page(answer.url, "mention-problem", self.mara)[0])
        self.change(task, self.mara, description="@guest")
        self.assertIn("guest", self.problems(task, self.mara)[0])
        self.change(task, self.mara, priority="high")
        self.assertEqual(self.problems(task, self.mara), [])
        self.assertEqual([self.unread(c) for c in (self.guest, self.rita)], [0, 0])

    def test_the_longest_name(self):
        self.names("Ann", "Ann Lee", "Ann Lee Berg", "Anna")
        self.join(self.roof, "Ann", "worker")
        self.join(self.roof, "Ann Lee Berg", "worker")
        task = self.new_task("ROOF", self.mara)
        for text, told, problem in (
            ("@Ann", ["Ann"], []),
            ("@ann, @ANN  LEE BERG!", ["Ann", "Ann Lee Berg"], []),
            ("@Ann Lee's idea", [], ["Ann Lee"]),  # she is meant, and not Ann
            ("@Anna", [], ["Anna"]),
            ("@Ann Leeds", ["Ann"], []),
            ("@Annabel or x@Ann or https://a.example/@Ann", [], []),
            ("**@Ann** _@Ann_ (@Ann)", ["Ann"], []),
            ("@ Ann @nobody", [], []),
        ):
            self.clear()
            problems = self.comment(task, text)
            self.assertEqual(self.told(), told, text)
            self.assertEqual(len(problems), len(problem), text)
            for name in problem:
                self.assertIn(f": {name}.", problems[0])

    def test_locked_people_and_shared_names(self):
        self.names("Kim")
        task = self.new_task(client=self.mara)
        self.user("Kim").set_locked(True)
        self.assertIn("Kim", self.comment(task, "@Kim")[0])
        self.assertEqual(self.told(), [])
        User = type(self.user("wim"))
        User.objects.create(name="kim", email="k2@example.org")
        self.assertEqual(self.comment(task, "@Kim"), [])
        self.assertEqual(self.told(), ["kim"])


class SettingsTest(InboxTest):
    def test_general_and_for_a_project(self):
        address = "/inbox-settings/wanted/WATCHED"
        boxes = self.wim.get("/inbox-settings").content.decode()
        self.assertEqual(len(re.findall(r'data-testid="wanted"[^>]* checked', boxes)), 9)
        task, other = self.new_task(), self.new_task("ROOF")
        self.post(self.wim, address, wanted="0")
        self.change(task, self.mara, status="waiting")
        self.assertEqual(self.rows(self.wim), [])
        entries = {"project": "ROOF", "project_reason": "watched"}
        self.post(self.wim, "/inbox-settings/project", **entries, project_wanted="yes")
        self.change(task, self.mara, status="new")
        self.change(other, self.mara, status="waiting")
        self.assertEqual(self.reasons(self.wim), ["watched"])
        self.post(self.wim, "/inbox-settings/project", **entries, project_wanted="as usual")
        self.comment(other, "Hm")
        self.assertEqual(len(self.rows(self.wim)), 1)
        self.post(self.wim, address, wanted="1")
        self.post(self.wim, "/inbox-settings/project", **entries, project_wanted="no")
        self.comment(other, "Hm")
        self.comment(task, "Hm")
        self.assertEqual(len(self.rows(self.wim)), 2)

    def test_refused(self):
        for address, entries, reason in (
            ("project", {"project": "ROOF"}, "Choose the project"),  # not there for guest
            ("project", {"project_reason": "x", "project_wanted": "yes"}, "Reason"),
            ("mute", {"mute_project": "HALL"}, "until which"),
            ("mute", {"mute_project": "HALL", "mute_until": "soon"}, "2027-05-14"),
            ("stand-in", {"stand_in": self.user("wim").pk}, "first day"),
            ("stand-in", {"stand_in": self.user("guest").pk}, "from the list"),
            ("stand-in", {"stand_in": self.user("wim").pk, "from": day(3), "to": day(2)}, "ends"),
        ):
            answer = self.guest.post(f"/inbox-settings/{address}", entries)
            if entries.get("project") == "ROOF":
                reason = "from the list"
            self.refuse(answer, reason)
        self.assertNotContains(self.guest.get("/inbox-settings"), "ROOF")
        self.assertEqual(self.wim.post("/inbox-settings/wanted/x").status_code, 404)

    def test_mute(self):
        task = self.new_task()
        self.post(self.wim, "/inbox-settings/mute", mute_project="HALL", mute_until=day(16))
        self.change(task, self.mara, status="waiting")
        self.assertEqual(self.rows(self.wim), [])
        self.comment(task, "But @wim")
        self.assertEqual(self.reasons(self.wim), ["mentioned"])
        self.clear()
        for days, count in ((2, 0), (1, 1)):  # the 16th belongs to it
            self.later(days=days)
            self.comment(task, "Hm")
            self.assertEqual(len(self.rows(self.wim)), count)

    def test_mute_and_the_daily_work(self):
        self.give(due=day(12))
        self.post(self.wim, "/inbox-settings/mute", mute_project="HALL", mute_until=day(20))
        self.daily(day(19))
        self.assertEqual(self.rows(self.wim), [])
        self.daily(day(21))
        self.assertEqual(self.reasons(self.wim), ["late"])


class StandInTest(InboxTest):
    def away(self, client, name, first=14, last=20):
        self.post(
            client, "/inbox-settings/stand-in",
            **{"stand_in": self.user(name).pk, "from": day(first), "to": day(last)},
        )  # fmt: skip

    def instead(self, client):
        return self.on_page("/inbox", "instead-of", client)

    def test_what_is_copied(self):
        self.away(self.wim, "olaf")
        task = self.new_task(client=self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.reasons(self.olaf), ["given to me"])
        self.assertEqual(self.instead(self.olaf), ["wim"])
        self.assertEqual(self.instead(self.wim), [])
        self.clear()
        self.comment(task, "@wim")  # neither given nor waiting
        self.assertEqual(self.rows(self.olaf), [])
        self.new_task(client=self.olaf, assignee=self.user("wim").pk)  # by himself
        self.assertEqual(self.rows(self.olaf), [])

    def test_only_in_the_period(self):
        self.away(self.wim, "olaf", 15, 16)
        for days, count in ((0, 0), (1, 1), (1, 2), (1, 2)):
            self.later(days=days)
            self.new_task(client=self.mara, assignee=self.user("wim").pk)
            self.assertEqual(len(self.rows(self.olaf)), count)

    def test_only_what_they_may_see(self):
        self.away(self.wim, "guest")
        self.new_task("ROOF", self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.unread(self.guest), 0)
        self.new_task(client=self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.unread(self.guest), 1)

    def test_what_waits(self):
        self.away(self.mara, "olaf")
        self.post(self.wim, "/p/HALL/documents/files", title="Plan", kind="drawing",
                  file=SimpleUploadedFile("a.pdf", b"a"))  # fmt: skip
        self.post(self.wim, "/d/1/hand-in", seen="1 draft")
        self.assertEqual(self.reasons(self.olaf), ["waiting for me"])
        self.assertEqual(self.instead(self.olaf), ["mara"])

    def test_one_message_for_me_and_the_other(self):
        task = self.new_task(client=self.olaf)
        self.away(self.wim, "olaf")
        self.change(task, self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.reasons(self.olaf), ["given to me"])
        self.assertEqual(self.instead(self.olaf), ["wim"])

    def test_nobody_any_more(self):
        self.away(self.wim, "olaf")
        self.post(self.wim, "/inbox-settings/stand-in", **{"stand_in": "", "from": "", "to": ""})
        self.new_task(client=self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.rows(self.olaf), [])


class PageTest(InboxTest):
    def test_the_order_and_the_filters(self):
        self.new_task(client=self.mara, title="A", assignee=self.user("wim").pk)
        self.later(minutes=1)
        self.new_task("ROOF", self.mara, title="B", assignee=self.user("wim").pk)
        self.later(minutes=1)
        self.new_task(client=self.mara, title="C", description="@wim")

        def titles(**filters):
            return [title for _, title, _ in self.rows(self.wim, **filters)]

        self.assertEqual(titles(), ["C", "B", "A"])
        self.assertEqual(titles(filter_project="HALL"), ["C", "A"])
        self.assertEqual(titles(filter_reason="given to me"), ["B", "A"])
        self.assertEqual(titles(filter_project="HALL", filter_reason="given to me"), ["A"])
        self.post(self.wim, f"/inbox/{Message.objects.get(reason='mentioned').pk}/read")
        self.assertEqual(titles(unread_only="on"), ["B", "A"])
        self.assertEqual(titles(), ["C", "B", "A"])
        self.post(self.wim, "/inbox/read", query="filter_project=HALL")
        self.assertEqual((titles(unread_only="on"), self.unread(self.wim)), ([], 0))
        self.refuse(self.wim.get("/inbox?filter_reason=x"), "Reason")

    def test_opening_the_task(self):
        task = self.new_task(client=self.mara, assignee=self.user("wim").pk)
        other = self.new_task(client=self.mara, assignee=self.user("wim").pk)
        self.assertEqual(self.unread(self.wim), 2)
        self.assertEqual(self.unread(self.wim, f"/t/{task.pk}"), 1)
        self.assertEqual(self.unread(self.wim, f"/t/{other.pk}"), 0)

    def test_later(self):
        task = self.new_task(client=self.mara, assignee=self.user("wim").pk)
        address = f"/inbox/{Message.objects.get().pk}"
        for wrong in ("", day(14), day(13), "soon"):
            self.assertEqual(
                self.wim.post(f"{address}/later", {"later_day": wrong}).status_code, 422
            )
        self.assertEqual(
            self.mara.post(f"{address}/later", {"later_day": day(20)}).status_code, 404
        )
        self.post(self.wim, f"{address}/later", later_day=day(20))
        self.assertEqual((self.rows(self.wim), self.unread(self.wim)), ([], 0))
        self.wim.get(f"/t/{task.pk}")  # doesn't count as read: it comes back
        self.post(self.wim, "/inbox/read")
        self.daily(day(19))
        self.assertEqual(self.rows(self.wim), [])
        self.daily(day(20))
        self.assertEqual((len(self.rows(self.wim)), self.unread(self.wim)), (1, 1))
        self.wim.get(f"/t/{task.pk}")
        self.daily(day(20))
        self.assertEqual(self.unread(self.wim), 0)

    def test_what_was_lost_from_sight(self):
        task = self.new_task("ROOF", self.mara, title="Hidden beam", assignee=self.user("wim").pk)
        self.comment(task, "@olaf secret")
        number = Message.objects.get(user=self.user("olaf")).pk
        member = Membership.objects.get(project=self.roof, user=self.user("olaf"))
        self.post(self.admin, f"/p/ROOF/members/{member.pk}/remove")
        self.assertEqual((self.rows(self.olaf), self.unread(self.olaf)), ([], 0))
        self.assertNotContains(self.olaf.get("/inbox"), "Hidden beam")
        for action in ("open", "read", "later"):
            call = self.olaf.get if action == "open" else self.olaf.post
            self.assertEqual(call(f"/inbox/{number}/{action}").status_code, 404)
        self.post(self.mara, f"/t/{task.pk}/delete")
        self.assertEqual(self.rows(self.wim), [])


class DailyTest(InboxTest):
    def setUp(self):
        super().setUp()
        Project.objects.filter(pk=self.hall.pk).update(works_on="12345")

    def test_late_and_tomorrow(self):
        self.give(title="Late", due=day(12))
        self.give(title="Today", due=day(13))
        self.give(title="Tomorrow", due=day(14))
        self.give("olaf", title="Done", due=day(12), percent="100")
        self.change(Task.objects.get(title="Done"), self.olaf, status="done")
        self.clear()
        for _ in range(2):  # the second time changes nothing
            self.daily(day(13))
            self.assertEqual(
                sorted(row[:2] for row in self.rows(self.wim)),
                [("due tomorrow", "Tomorrow"), ("late", "Late")],
            )
            self.assertEqual(self.reasons(self.mara), ["summary"] * 2)
            self.assertEqual(self.rows(self.olaf), [])
            self.post(self.wim, "/inbox/read")
        self.assertEqual(self.unread(self.wim), 0)
        self.daily(day(14))
        self.assertEqual(self.reasons(self.wim, unread_only="on"), ["late", "late"])

    def test_not_on_free_days(self):
        self.give(due=day(14))
        self.new_task("ROOF", self.mara, assignee=self.user("wim").pk, due=day(14))  # every day
        self.clear()
        self.daily(day(15))
        self.assertEqual([m.project.key for m in Message.objects.filter(reason="late")], ["ROOF"])
        Holiday.objects.create(day=date(2027, 5, 17), name="Whit Monday")
        self.clear()
        self.daily(day(17))
        self.assertEqual(self.rows(self.wim), [])
        self.daily(day(18))
        self.assertEqual(self.reasons(self.wim), ["late", "late"])

    def test_only_for_the_administrator(self):
        self.assertEqual(self.mara.get(f"/daily?day={day(14)}").status_code, 403)
        for wrong in ("", "x", "0001-01-02", "9999-12-31"):
            self.assertEqual(self.admin.get("/daily", {"day": wrong}).status_code, 422)
        self.assertEqual(self.admin.get("/daily").status_code, 200)

    def test_old_ones(self):
        for title in ("Read", "Unread"):
            self.new_task(client=self.mara, title=title, assignee=self.user("wim").pk)
        self.wim.get(f"/t/{Task.objects.get(title='Read').pk}")
        self.daily("2027-08-12")
        self.assertEqual(len(self.rows(self.wim)), 2)
        self.daily("2027-08-13")
        self.assertEqual([title for _, title, _ in self.rows(self.wim)], ["Unread"])

    def test_what_was_made_for_a_day_to_come_is_not_old_then(self):
        self.give(due=day(12))
        for _ in range(2):
            self.daily("2027-11-15")
            self.assertEqual(self.reasons(self.wim), ["late"])
            self.post(self.wim, "/inbox/read")

    def test_by_itself(self):
        """One message after days on which nobody was there, and none for looking again"""
        self.give(due=day(13))
        with patch.object(inbox.daily, "_done", None):
            self.assertEqual(self.reasons(self.wim), ["late"])
            self.later(days=6)
            self.assertEqual(self.reasons(self.wim), ["late", "late"])
            inbox.daily._done = None  # another process
            self.assertEqual(self.reasons(self.wim), ["late", "late"])
            self.assertEqual(self.reasons(self.mara), ["summary"] * 4)

    def test_a_failure_does_not_stop_the_page(self):
        with (
            patch.object(inbox.daily, "_done", None),
            patch("inbox.daily.run", side_effect=OSError),
        ):
            DailyRun.objects.all().delete()
            with self.assertLogs("django.inbox", "ERROR"):
                self.assertEqual(self.wim.get("/inbox").status_code, 200)

    def test_summary(self):
        self.new_task(title="Before")
        self.later(days=3)  # Monday
        done, _ = (
            self.new_task(title="Built", due=day(18)),
            self.new_task(title="Open", due=day(19)),
        )
        self.change(done, status="done")
        self.post(self.wim, f"/t/{done.pk}/hours", day=day(17), time="2:30", work_kind="1")
        reopened = self.new_task(title="Again")
        self.change(reopened, status="done")
        self.change(reopened, status="in progress")
        self.clear()
        self.daily(day(25))  # a Tuesday: nobody was there on Monday
        rows = [row for row in self.rows(self.mara) if row[1] == "Town hall"]
        self.assertEqual([row[0] for row in rows], ["summary"])
        for text in (
            "2027-05-17 to 2027-05-23",
            "Finished: 1",
            "Built”",
            "New: 3",
            "Late now: 1",
            "2:30",
        ):
            self.assertIn(text, rows[0][2])
        self.assertEqual(len(self.rows(self.mara)), 2)  # and one for the roof
        self.assertEqual([self.rows(c) for c in (self.wim, self.admin)], [[], []])
        self.daily(day(26))
        self.daily(day(24))
        self.assertEqual(len(self.rows(self.mara)), 2)
        self.daily(day(31))
        self.assertEqual(len(self.rows(self.mara)), 4)
        self.assertEqual(timezone.localdate(), date(2027, 5, 17))
