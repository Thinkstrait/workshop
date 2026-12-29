"""Tasks that come back"""

import re
from datetime import date, datetime
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from inbox.models import Message
from people.models import Team
from projects.models import Holiday, Project
from tasks.models import Repeat, Task

from .test_structure import StructureTest

WAY = {"repeat_way": "by calendar"}
AFTER = {"repeat_way": "after done"}


@override_settings(SESSION_COOKIE_AGE=10**8)
class RepeatTest(StructureTest):
    """Today is Monday, 2027-05-03, until at() says something else. The work of a day is only done
    where a test asks for it."""

    def setUp(self):
        self.at("2027-05-03")
        for patched in (
            mock.patch("django.utils.timezone.now", lambda: self.now),
            mock.patch("inbox.middleware.by_itself", lambda: None),
        ):
            patched.start()
            self.addCleanup(patched.stop)
        super().setUp()
        Project.objects.update(works_on="12345")

    def at(self, day):
        self.now = timezone.make_aware(datetime.fromisoformat(f"{day} 12:00"))

    def repeat(self, task, every, unit, begin, status=302, client=None, **fields):
        entries = {"repeat_every": every, "repeat_unit": unit, "repeat_from": begin} | WAY
        answer = (client or self.wim).post(f"/t/{task.pk}/repeat", entries | fields)
        self.assertEqual(answer.status_code, status, self.error(answer))
        return answer

    def do(self, task, what):
        self.assertEqual(self.wim.post(f"/t/{task.pk}/repeat/{what}").status_code, 302)

    def daily(self, on):
        answer = self.admin.get(f"/daily?day={on}")
        self.assertEqual(answer.status_code, 200, self.error(answer))

    def next_day(self, task):
        found = self.on_page(f"/t/{task.pk}", "next-day")
        return found[0] if found else None

    def newest(self):
        return Task.objects.order_by("-pk").first()

    def starts(self, title="Clean"):
        return [str(t.start) for t in Task.objects.filter(title=title).order_by("pk")]

    def follow(self, task, count):
        """The days of the next ones, as the page shows them before each is made"""
        found = []
        for _ in range(count):
            found.append(self.next_day(task))
            self.daily(found[-1])
        return found


class RhythmTest(RepeatTest):
    def row(self, every, unit, begin, count, **fields):
        task = self.new_task(title="Clean", start=begin)
        self.repeat(task, every, unit, begin, **fields)
        days = self.follow(task, count)
        begun = [str(t.start) for t in Task.objects.get(pk=task.pk).repeat.tasks.order_by("pk")]
        self.assertEqual(begun[1:], days)
        return days

    def test_days_and_weeks(self):
        self.assertEqual(
            self.row(3, "days", "2027-05-03", 3), ["2027-05-06", "2027-05-10", "2027-05-12"]
        )
        self.assertEqual(self.row(2, "weeks", "2027-05-03", 2), ["2027-05-17", "2027-05-31"])

    def test_the_31st(self):
        Project.objects.update(works_on="1234567")
        self.assertEqual(
            self.row(1, "months", "2027-12-31", 5),
            ["2028-01-31", "2028-02-29", "2028-03-31", "2028-04-30", "2028-05-31"],
        )

    def test_a_free_day_does_not_change_the_rhythm(self):
        # The 15th: May a Saturday, August a Sunday
        self.assertEqual(
            self.row(1, "months", "2027-04-15", 4),
            ["2027-05-17", "2027-06-15", "2027-07-15", "2027-08-16"],
        )
        Holiday.objects.create(day=date(2027, 5, 17), name="Whit Monday")
        self.assertEqual(self.row(1, "weeks", "2027-05-10", 2), ["2027-05-18", "2027-05-24"])

    def test_weekdays(self):
        self.assertEqual(
            self.row("", "weekdays", "2027-05-03", 4, weekdays=["1", "4"]),
            ["2027-05-06", "2027-05-10", "2027-05-13", "2027-05-17"],
        )
        self.assertEqual(
            self.row(2, "weekdays", "2027-05-03", 3, weekdays=["1", "5"]),
            ["2027-05-07", "2027-05-17", "2027-05-21"],
        )
        # Saturday, Sunday and Monday are all on Monday: one task
        self.assertEqual(
            self.row(1, "weekdays", "2027-05-05", 3, weekdays=["1", "6", "7"]),
            ["2027-05-10", "2027-05-17", "2027-05-24"],
        )

    def test_last_working_day(self):
        Holiday.objects.create(day=date(2027, 6, 30), name="Local")
        self.assertEqual(
            self.row(1, "last working day", "2027-04-30", 3),
            ["2027-05-31", "2027-06-29", "2027-07-30"],
        )
        self.assertEqual(self.row(1, "last working day", "2027-05-03", 1), ["2027-05-31"])

    def test_the_end(self):
        task = self.new_task(title="Clean", start="2027-05-03")
        self.repeat(task, 1, "weeks", "2027-05-03", repeat_times="3")
        self.assertEqual(self.follow(task, 2), ["2027-05-10", "2027-05-17"])
        self.assertEqual(self.next_day(task), "–")
        self.daily("2027-06-30")
        self.assertEqual(len(self.starts()), 3)
        self.repeat(task, 1, "weeks", "2027-05-03", repeat_until="2027-05-31")
        self.assertEqual(self.follow(task, 2), ["2027-05-24", "2027-05-31"])
        self.assertEqual(self.next_day(task), "–")

    def test_days_on_which_nobody_was_there(self):
        task = self.new_task(title="Clean", start="2027-05-03")
        self.repeat(task, 1, "weeks", "2027-05-03")
        self.daily("2027-05-09")
        self.assertEqual(len(self.starts()), 1)
        self.daily("2027-05-25")
        self.daily("2027-05-25")
        self.assertEqual(self.starts(), ["2027-05-03", "2027-05-10", "2027-05-17", "2027-05-24"])
        self.assertIn(
            "tasks that came back: 0", self.admin.get("/daily?day=2027-05-25").content.decode()
        )

    def test_refusals(self):
        task = self.new_task(start="2027-05-03")
        for every, unit, begin, fields, word in (
            ("", "weeks", "2027-05-03", {}, "how many"), (0, "days", "2027-05-03", {}, "whole number"),
            (1, "years", "2027-05-03", {}, "Choose"), (1, "days", "", {}, "from which"),
            (1, "weekdays", "2027-05-03", {}, "at least one"),
            (1, "days", "2027-05-03", {"repeat_until": "2027-05-02"}, "before"),
            (1, "days", "2027-05-03", {"repeat_times": "x"}, "How often"),
            (1, "days", "2026-05-03", {}, "at once"), (1, "days", "9999-12-31", {}, None),
        ):  # fmt: skip
            if word:
                self.assertIn(
                    word, self.error(self.repeat(task, every, unit, begin, 422, **fields))
                )
                self.assertFalse(Repeat.objects.exists())
        self.repeat(task, 1, "days", "9999-12-31")
        self.assertEqual(self.next_day(task), "–")
        self.repeat(task, 1, "days", "2027-05-03", status=403, client=self.rita)
        self.assertEqual(self.on_page(f"/t/{task.pk}", "save-repeat", self.rita), [])
        self.assertEqual(self.on_page(f"/t/{task.pk}", "next-day", self.rita), ["–"])


class PauseTest(RepeatTest):
    def setUp(self):
        super().setUp()
        self.task = self.new_task(title="Clean", start="2027-05-03", due="2027-05-04")
        self.repeat(self.task, 1, "weeks", "2027-05-03")

    def test_pause(self):
        self.do(self.task, "pause")
        self.assertEqual(self.next_day(self.task), "–")
        self.assertEqual(len(self.on_page(f"/t/{self.task.pk}", "resume-repeat")), 1)
        for day in ("2027-05-10", "2027-05-17", "2027-05-18"):
            self.at(day)
            self.daily(day)
        self.assertEqual(len(self.starts()), 1)
        self.do(self.task, "resume")
        self.assertEqual(self.next_day(self.task), "2027-05-24")
        self.daily("2027-05-24")
        self.assertEqual(self.starts(), ["2027-05-03", "2027-05-24"])

    def test_going_on_on_the_very_day(self):
        self.do(self.task, "pause")
        self.at("2027-05-10")
        self.daily("2027-05-10")
        self.do(self.task, "resume")
        self.assertEqual(self.starts(), ["2027-05-03", "2027-05-10"])
        self.daily("2027-05-10")
        self.assertEqual(len(self.starts()), 2)

    def test_stop(self):
        self.daily("2027-05-10")
        self.do(self.newest(), "stop")
        self.daily("2027-05-17")
        self.assertEqual(len(self.starts()), 2)
        self.assertFalse(Repeat.objects.exists())
        self.assertIsNone(self.next_day(self.task))

    def test_change_for_the_future(self):
        self.daily("2027-05-10")
        newest = self.newest()
        self.repeat(newest, 1, "months", "2027-05-20")
        self.assertEqual(self.next_day(self.task), "2027-05-20")
        self.change(newest, title="Sweep", description="All of it")
        self.assertEqual(self.follow(self.task, 2), ["2027-05-20", "2027-06-21"])
        self.assertEqual(self.newest().title, "Sweep")
        self.assertEqual(Task.objects.get(pk=self.task.pk).title, "Clean")
        self.repeat(newest, 1, "days", "2027-05-20", status=409, repeat_version=1)

    def test_in_a_template_and_in_the_archive(self):
        Project.objects.filter(key="HALL").update(is_template=True)
        self.daily("2027-05-10")
        self.assertIsNone(self.next_day(self.task))
        self.repeat(self.task, 1, "weeks", "2027-05-03", status=422)
        Project.objects.filter(key="HALL").update(is_template=False, archived_at=timezone.now())
        self.daily("2027-05-17")
        self.assertEqual(len(self.starts()), 1)


class AfterTest(RepeatTest):
    def test_after_it_is_done(self):
        task = self.new_task(title="Clean", start="2027-05-03", due="2027-05-04")
        self.repeat(task, 10, "days", "2027-05-03", **AFTER)
        self.assertEqual(self.next_day(task), "–")
        self.daily("2027-06-30")
        self.assertEqual(len(self.starts()), 1)
        self.at("2027-05-12")
        self.change(task, status="done")
        self.assertEqual(self.starts(), ["2027-05-03", "2027-05-24"])  # the 22nd is a Saturday
        self.assertEqual(str(self.newest().due), "2027-05-25")
        self.assertEqual(self.next_day(task), "2027-05-24")
        self.assertEqual(self.next_day(self.newest()), "–")
        self.change(task, status="in progress")
        self.change(task, status="done")
        self.assertEqual(len(self.starts()), 2)
        self.wim.post("/tasks/change", {"pick": self.newest().pk, "set_status": "cancelled"})
        self.assertEqual(len(self.starts()), 3)

    def test_other_units(self):
        for every, unit, fields, expected in (
            (1, "months", {}, "2027-06-14"), (2, "weeks", {}, "2027-05-26"),
            (1, "weekdays", {"weekdays": ["1", "3"]}, "2027-05-17"),
            (2, "weekdays", {"weekdays": ["1", "3"]}, "2027-05-24"),
            (1, "last working day", {}, "2027-05-31"),
        ):  # fmt: skip
            self.at("2027-05-03")
            task = self.new_task(title="Clean", start="2027-05-03")
            self.repeat(task, every, unit, "2027-05-03", **AFTER | fields)
            self.at("2027-05-12")
            self.change(task, status="done")
            self.assertEqual(str(self.newest().start), expected, unit)

    def test_closed_by_the_system_and_the_end(self):
        top = self.new_task(title="Top")
        low = self.new_task(title="Low", parent=top.pk, start="2027-05-03", due="2027-05-03")
        self.repeat(top, 1, "weeks", "2027-05-03", repeat_times="2", **AFTER)
        self.change(low, status="done")
        self.change(top, status="done")
        lows = Task.objects.filter(title="Low").order_by("pk")
        self.assertEqual([str(t.start) for t in lows], ["2027-05-03", "2027-05-10"])
        self.assertEqual(lows[1].parent.title, "Top")
        self.assertEqual(str(lows[1].parent.start), "2027-05-10")
        self.change(lows[1], status="done")
        self.change(lows[1].parent, status="done")
        self.assertEqual(lows.count(), 2)

    def test_pause_and_go_on(self):
        task = self.new_task(title="Clean", start="2027-05-03")
        self.repeat(task, 1, "weeks", "2027-05-03", **AFTER)
        self.do(task, "pause")
        self.change(task, status="done")
        self.assertEqual(len(self.starts()), 1)
        self.at("2027-05-20")
        self.do(task, "resume")
        self.assertEqual(self.starts(), ["2027-05-03", "2027-05-20"])

    def test_set_on_a_closed_one(self):
        task = self.new_task(title="Clean", start="2027-05-03")
        self.change(task, status="done")
        self.repeat(task, 1, "weeks", "2027-05-03", **AFTER)
        self.assertEqual(self.starts(), ["2027-05-03", "2027-05-10"])


class SameTest(RepeatTest):
    def test_what_is_the_same(self):
        above = self.new_task(title="Above")
        top = self.new_task(
            title="Clean", description="All", type="Defect", parent=above.pk, priority="high"
        )
        low = self.new_task(title="Low", parent=top.pk, start="2027-05-04", due="2027-05-07",
                            estimate="4", assignee=self.user("wim").pk)  # fmt: skip
        first = self.new_task(title="Before", parent=top.pk, start="2027-05-03", due="2027-05-03")
        self.wim.post(f"/t/{top.pk}/checks", {"check_text": "Bucket"})
        top.checklist.update(checked=True)
        self.change(low, percent=50)
        self.wim.post(f"/t/{low.pk}/comments", {"comment": "Hello"})
        self.repeat(top, 1, "weeks", "2027-05-03")
        Message.objects.all().delete()
        self.daily("2027-05-10")
        new = Task.objects.filter(title="Clean").last()
        self.assertEqual((new.parent, new.description, new.type.name), (above, "All", "Defect"))
        self.assertEqual((new.percent, new.status.name, new.estimate), (0, "new", 4))
        self.assertEqual([(p.text, p.checked) for p in new.checklist.all()], [("Bucket", False)])
        low2, before2 = (new.subtasks.get(title=name) for name in ("Low", "Before"))
        self.assertEqual((str(low2.start), str(low2.due)), ("2027-05-11", "2027-05-14"))
        self.assertEqual(str(before2.start), "2027-05-10")
        self.assertEqual(low2.assignee.name, "wim")
        self.assertFalse(low2.comments.exists())
        self.assertIsNotNone(first.pk)
        told = Message.objects.get(user=self.user("wim"), reason="given to me")
        self.assertEqual((told.task, str(told.day)), (low2, "2027-05-10"))

    def test_without_days(self):
        task = self.new_task(title="Clean")
        self.repeat(task, 1, "weeks", "2027-05-03")
        self.daily("2027-05-10")
        self.assertEqual((str(self.newest().start), self.newest().due), ("2027-05-10", None))

    def test_when_the_one_above_is_done(self):
        above = self.new_task(title="Above")
        task = self.new_task(title="Clean", start="2027-05-03", parent=above.pk)
        self.repeat(task, 1, "weeks", "2027-05-03")
        self.change(task, status="done")
        self.change(above, status="done")
        self.daily("2027-05-10")
        self.assertIsNone(self.newest().parent)

    def test_a_person_who_cannot_have_it(self):
        self.join(self.hall, "rita", "manager")
        self.join(self.hall, "guest", "worker")
        guest = self.user("guest")
        task = self.new_task(title="Clean", start="2027-05-03", assignee=guest.pk)
        self.repeat(task, 1, "weeks", "2027-05-03")
        guest.set_locked(True)
        Message.objects.all().delete()
        self.daily("2027-05-10")
        self.assertIsNone(self.newest().assignee)
        told = Message.objects.filter(reason="waiting for me")
        self.assertEqual({one.user.name for one in told}, {"rita", "admin"})
        self.assertIn("guest is locked", told[0].lines[0])
        self.assertEqual(told[0].task, self.newest())
        guest.set_locked(False)
        self.daily("2027-05-17")
        self.assertEqual(self.newest().assignee, guest)  # they can have it again
        self.hall.memberships.filter(user=guest).delete()
        self.daily("2027-05-24")
        self.assertIsNone(self.newest().assignee)
        self.assertIn("can't work in this project", told.order_by("-pk").first().lines[0])
        self.change(self.newest(), assignee=self.user("wim").pk)
        self.daily("2027-05-31")
        self.assertEqual(self.newest().assignee.name, "wim")

    def test_a_team(self):
        team = Team.objects.create(name="Roofers", lead=self.user("wim"))
        team.people.add(self.user("wim"))
        task = self.new_task(title="Clean", start="2027-05-03", assignee=f"team-{team.pk}")
        self.repeat(task, 1, "weeks", "2027-05-03")
        self.daily("2027-05-10")
        self.assertEqual(self.newest().team, team)

    def test_the_form(self):
        task = self.new_task(start="2027-05-03")
        page = self.wim.get(f"/t/{task.pk}").content.decode()
        for name in ("repeat-every", "repeat-unit", "repeat-way", "repeat-from", "repeat-until",
                     "repeat-times", "save-repeat"):  # fmt: skip
            self.assertEqual(page.count(f'data-testid="{name}"'), 1, name)
        self.assertEqual(page.count('data-testid="weekdays"'), 7)
        self.assertRegex(page, r'data-testid="weekdays"[^>]*>\s*Wednesday\s*</label>')
        for word in (
            "days",
            "weeks",
            "months",
            "weekdays",
            "last working day",
            "by calendar",
            "after done",
        ):
            self.assertIn(f'<option value="{word}"', page)
        self.assertNotIn("next-day", page)
        self.repeat(
            task, 2, "weekdays", "2027-05-03", weekdays=["3", "5"], repeat_until="2027-12-31"
        )
        page = self.wim.get(f"/t/{task.pk}").content.decode()
        self.assertEqual(len(re.findall(r'data-testid="weekdays"[^>]*checked', page)), 2)
        self.assertIn("on Wednesday, Friday, every 2 weeks, from 2027-05-03 until 2027-12-31", page)
