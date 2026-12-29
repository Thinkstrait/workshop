"""Hours: entering them, the week sheet, the clock, months, reports, overtime. Run: ./test.sh"""

import csv
import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from hours.amounts import as_decimal, read_minutes, show
from hours.clock import parts
from hours.models import Clock, Entry, EntryChange, Month, WeekHours, WorkKind
from projects.models import Holiday, Project
from tasks.models import Task

from .test_rules import RuleTest


class AmountTest(SimpleTestCase):
    def test_reading(self):
        for text, minutes in (
            ("1:30", 90),
            ("1.5", 90),
            ("1,5", 90),
            ("90m", 90),
            (" 90 M ", 90),
            ("90min", 90),
            ("1.5h", 90),
            ("2", 120),
            (".5", 30),
            ("8.", 480),
            ("0:05", 5),
            ("1.33", 80),
            ("0.33", 20),
            ("0", 0),
            ("24:00", 1440),
            ("0.0083333333", 0),
            ("0.025", 2),
        ):
            self.assertEqual(read_minutes(text), minutes, text)
        for text in (
            "",
            "1:60",
            "1:5",
            "-1",
            "1:30:00",
            "1 30",
            "abc",
            "1.5m",
            "1.2,3",
            "٣",
            ".",
            "h",
            "1e3",
        ):
            self.assertIsNone(read_minutes(text), text)

    def test_showing(self):
        self.assertEqual(
            [show(m) for m in (0, 5, 90, 6000, -90)], ["0:00", "0:05", "1:30", "100:00", "-1:30"]
        )
        self.assertEqual([as_decimal(m) for m in (90, 20, 40, 1)], ["1.50", "0.33", "0.67", "0.02"])


class PartsTest(SimpleTestCase):
    def split(self, begin, end, zone="Europe/Berlin"):
        with timezone.override(zone):
            here = timezone.get_current_timezone()
            begin, end = (datetime(*moment, tzinfo=here).astimezone(UTC) for moment in (begin, end))
            return [(f"{day:%m-%d}", minutes) for day, minutes in parts(begin, end)]

    def test_rounding_and_midnight(self):
        for begin, end, expected in (
            ((2027, 5, 14, 9, 0), (2027, 5, 14, 9, 1), [("05-14", 1)]),
            ((2027, 5, 14, 9, 0), (2027, 5, 14, 9, 1, 1), [("05-14", 2)]),
            ((2027, 5, 14, 9, 0), (2027, 5, 14, 9, 0), [("05-14", 1)]),
            ((2027, 5, 14, 23, 0), (2027, 5, 15, 0, 0), [("05-14", 60)]),
            ((2027, 5, 14, 23, 49, 30), (2027, 5, 15, 0, 10, 1), [("05-14", 11), ("05-15", 11)]),
            ((2027, 5, 14, 12), (2027, 5, 16, 1), [("05-14", 720), ("05-15", 1440), ("05-16", 60)]),
            # The clocks are put forward and back
            ((2027, 3, 27, 23), (2027, 3, 29, 1), [("03-27", 60), ("03-28", 1380), ("03-29", 60)]),
            ((2027, 10, 30, 23), (2027, 11, 1, 1), [("10-30", 60), ("10-31", 1440), ("11-01", 60)]),
        ):
            self.assertEqual(self.split(begin, end), expected)


class HoursTest(RuleTest):
    """rita manages the roof, wim works in both projects. Today is Friday, 2027-05-14."""

    now = datetime(2027, 5, 14, 12, tzinfo=UTC)

    def setUp(self):
        patched = patch("django.utils.timezone.now", lambda: self.now)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()
        self.join(self.roof, "rita", "manager")
        self.join(self.hall, "guest", "manager")
        self.planning, self.craft = WorkKind.objects.all()[:2]

    def enter(self, task, time="1:30", day="2027-05-14", client=None, person=None, **fields):
        entries = {"day": day, "time": time, "work_kind": self.craft.pk, "note": ""}
        if person:
            entries["for_person"] = self.user(person).pk
        return (client or self.wim).post(f"/t/{task.pk}/hours", entries | fields)

    def entered(self, *args, **kwargs):
        answer = self.enter(*args, **kwargs)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Entry.objects.latest("pk")

    def edit(self, entry, client=None, **fields):
        entries = {
            "day": entry.day,
            "time": entry.time,
            "work_kind": entry.kind_id,
            "note": entry.note,
            "version": entry.version,
        }
        return (client or self.wim).post(f"/t/{entry.task_id}/hours/{entry.pk}", entries | fields)

    def remove(self, entry, client=None):
        return (client or self.wim).post(f"/t/{entry.task_id}/hours/{entry.pk}/delete")

    def hand_in(self, client, month="2027-05"):
        answer = client.post(f"/months/{month}/hand-in")
        self.assertRedirects(answer, "/months")

    def approve(self, client, name, month="2027-05", way=""):
        found = Month.objects.get(user=self.user(name), first=f"{month}-01")
        return client.post(
            f"/approve/{found.pk}{way}", {"reason": "Friday is missing"} if way else {}
        )

    def texts(self, client, address, name):
        page = client.get(address).content.decode()
        found = re.findall(rf'data-testid="{name}"[^>]*>([^<]*)<', page)
        return [unescape(text).strip() for text in found]

    def count(self, client, address, name):
        return client.get(address).content.decode().count(f'data-testid="{name}"')


class EntryTest(HoursTest):
    def test_sums_on_the_task(self):
        top = self.new_task(estimate="2")
        sub = self.new_task(parent=top.pk, estimate="1.5")
        deep = self.new_task(parent=sub.pk, estimate="2")
        page = f"/t/{top.pk}"
        self.assertEqual(self.texts(self.rita, page, "time-used"), ["0:00"])
        self.entered(deep, "1,5")
        self.entered(top, "30m")
        self.assertEqual(self.texts(self.rita, page, "time-used"), ["2:00"])
        self.assertEqual(self.texts(self.rita, page, "time-left"), ["0:00"])
        self.assertEqual(self.count(self.wim, page, "over"), 0)
        self.entered(sub, "0:01")
        self.assertEqual(self.texts(self.rita, page, "time-left"), ["-0:01"])
        self.assertEqual(self.count(self.wim, page, "over"), 1)
        self.assertEqual(self.texts(self.wim, f"/t/{deep.pk}", "time-used"), ["1:30"])
        # The entries themselves are only on the page of their own task, and not for everybody.
        self.assertEqual([self.count(c, page, "time-row") for c in (self.wim, self.rita)], [1, 0])
        self.assertEqual(self.count(self.admin, page, "time-row"), 1)

    def test_what_is_refused(self):
        task, other = self.new_task(), self.new_task("ROOF")
        for time, day, reason in (
            ("", "2027-05-14", "Enter the hours"),
            ("1:75", "2027-05-14", "like 1:30"),
            ("0", "2027-05-14", "more than 0"),
            ("24:01", "2027-05-14", "only 24"),
            ("1", "2027-05-15", "future"),
            ("1", "0207-05-14", "too long ago"),
            ("1", "14.5.2027", "2027-05-14"),
        ):
            answer = self.enter(task, time, day)
            self.assertRefused(answer, reason, 422)
        self.assertFalse(Entry.objects.exists() or EntryChange.objects.exists())
        self.entered(task, "20:00")
        self.entered(other, "4:00")
        self.assertRefused(self.enter(task, "0:01"), "24 hours", 422)
        entry = Entry.objects.latest("pk")
        self.assertRefused(self.edit(entry, time="4:01"), "24 hours", 422)
        self.assertEqual(self.edit(entry, time="3:59").status_code, 302)
        self.entered(task, "0:01")
        self.entered(task, "9", client=self.admin)
        # A manager doesn't learn what somebody has done elsewhere.
        answer = self.enter(other, "1", client=self.rita, person="wim")
        self.assertRefused(answer, "wim would have more than 24 hours", 422)
        self.assertNotIn("25:00", self.error(answer))

    def test_who_can_enter(self):
        task, roof = self.new_task(), self.new_task("ROOF")
        self.assertRefused(self.enter(task, client=self.rita), "workers", 403)
        self.assertEqual(self.enter(roof, client=self.guest).status_code, 404)
        self.assertRefused(self.enter(task, person="guest"), "Only a manager", 403)
        self.assertEqual(self.count(self.wim, f"/t/{task.pk}", "for-person"), 0)
        self.assertEqual(self.count(self.rita, f"/t/{task.pk}", "add-time"), 0)
        self.assertEqual(self.count(self.rita, f"/t/{roof.pk}", "for-person"), 1)
        self.assertEqual(self.entered(roof, client=self.rita, person="wim").user, self.user("wim"))
        self.assertRefused(self.enter(roof, client=self.rita, person="guest"), "only possible", 422)
        self.assertEqual(self.entered(roof, client=self.rita).user, self.user("rita"))
        self.entered(task, client=self.admin)

    def test_change_and_delete(self):
        roof = self.new_task("ROOF")
        entry, mine = self.entered(roof), self.entered(roof, client=self.rita)
        self.assertEqual(self.edit(mine).status_code, 403)
        self.assertEqual(self.remove(mine).status_code, 403)
        self.assertEqual(self.wim.get(f"/t/{roof.pk}/hours/{mine.pk}").status_code, 403)
        self.assertEqual(self.edit(entry, time="2", note="x").status_code, 302)
        self.assertRefused(self.edit(entry, time="3"), "since you opened it", 409)
        entry.refresh_from_db()
        self.edit(entry)  # nothing is different
        self.assertEqual(self.texts(self.rita, "/time-history", "change-row"), [])
        self.edit(entry, self.rita, time="3", for_person=entry.user_id)
        entry.refresh_from_db()
        self.assertEqual((entry.time, entry.user.name, entry.note), ("3:00", "wim", "x"))
        self.edit(entry, self.rita, for_person=self.user("rita").pk)
        self.remove(Entry.objects.get(pk=entry.pk), self.rita)
        page = self.rita.get("/time-history").content.decode()
        self.assertEqual(page.count('data-testid="change-row"'), 2)  # the last one was her own
        self.assertIn("wim: 2027-05-14, 3:00, craft, “x”", page)
        self.assertEqual(self.count(self.rita, "/time-history?own=1", "change-row"), 6)
        self.assertEqual(self.count(self.guest, "/time-history?own=1", "change-row"), 0)
        self.assertRefused(self.wim.get("/time-history"), "managers", 403)
        self.enter(roof, client=self.rita, person="wim")
        self.remove(Entry.objects.latest("pk"), self.rita)
        self.assertEqual(self.count(self.admin, "/time-history", "change-row"), 4)

    def test_former_members_and_locked_people(self):
        roof = self.new_task("ROOF")
        entry = self.entered(roof)
        self.join(self.roof, "wim", "reader")
        self.assertRefused(self.enter(roof), "workers", 403)
        self.assertEqual(self.edit(entry, time="2").status_code, 302)
        self.roof.memberships.filter(user=self.user("wim")).delete()
        self.assertEqual(self.edit(entry, time="2").status_code, 404)
        page = self.wim.get("/week").content.decode()
        self.assertNotIn(roof.title, page)
        self.assertIn('value="2:00"', page)
        for rows in ("project", "task"):
            page = self.wim.get(f"/hours?rows={rows}&across=month").content.decode()
            self.assertIn("2:00", page)
            self.assertNotIn(roof.title, page)
            self.assertNotIn("Roof", page)
        answer = self.edit(Entry.objects.get(), self.rita, time="4", for_person=entry.user_id)
        self.assertEqual(answer.status_code, 302)

    def test_task_with_hours_stays(self):
        task = self.new_task()
        self.entered(task)
        self.assertRefused(self.admin.post(f"/t/{task.pk}/delete"), "has hours", 422)
        self.remove(Entry.objects.get())
        self.wim.post(f"/t/{task.pk}/clock")
        self.assertRefused(self.admin.post(f"/t/{task.pk}/delete"), "clock", 422)
        self.wim.post("/clock/drop")
        self.assertEqual(self.admin.post(f"/t/{task.pk}/delete").status_code, 302)
        self.assertEqual(self.count(self.admin, "/time-history?own=1", "change-row"), 2)

    def test_kinds(self):
        task = self.new_task()
        names = [k.name for k in WorkKind.objects.all()]
        self.assertEqual(names, ["planning", "craft", "travel", "site meeting"])
        self.assertEqual(self.wim.get("/work-kinds").status_code, 403)
        self.assertRefused(self.admin.post("/work-kinds", {"name": "Craft"}), "already", 422)
        entry = self.entered(task)
        self.admin.post(f"/work-kinds/{self.craft.pk}/remove")
        self.assertRefused(self.enter(task), "from the list", 422)
        self.assertEqual(self.edit(entry, time="2").status_code, 302)  # it can keep it
        self.admin.post("/work-kinds", {"name": "Craft"})
        self.assertEqual(Entry.objects.get().kind.name, "Craft")
        for kind in WorkKind.objects.all():
            answer = self.admin.post(f"/work-kinds/{kind.pk}/remove")
        self.assertRefused(answer, "At least one", 422)


class WeekTest(HoursTest):
    def cells(self, page="/week", client=None):
        """{(number, day of the month): text}"""
        page = (client or self.wim).get(page).content.decode()
        tags = re.findall(r'<input data-testid="cell"[^>]*>', page)
        found = [re.search(r'name="cell-(\d+)-\d+-\d+-(\d+)" value="([^"]*)"', tag) for tag in tags]
        return {(int(m[1]), int(m[2])): m[3] for m in found}

    def send(self, cells=None, client=None, day="2027-05-14", **fields):
        client = client or self.wim
        entries = {"day": day, "do": "save"}
        for (task, number), text in (cells or {}).items():
            entries[f"cell-{task.pk}-2027-05-{number:02}"] = text
        return client.post("/week", entries | fields)

    def seen(self, client=None):
        page = (client or self.wim).get("/week").content.decode()
        return unescape(re.search(r'name="seen" value="([^"]*)"', page)[1])

    def test_rows(self):
        mine = self.new_task(assignee=self.user("wim").pk)
        done = self.new_task(assignee=self.user("wim").pk)
        self.save(self.wim, done, status="done")
        before, other = self.new_task(title="before"), self.new_task("ROOF")
        self.entered(before, day="2027-05-06")
        self.assertEqual({number for number, _ in self.cells()}, {mine.pk})
        self.assertRedirects(self.send(do="last-week"), "/week?day=2027-05-10")
        self.assertRedirects(self.send(do="last-week"), "/week?day=2027-05-10")
        self.assertRedirects(
            self.send(do="add-row", task_number=f"#{other.pk}"), "/week?day=2027-05-10"
        )
        cells = self.cells()
        self.assertEqual({number for number, _ in cells}, {mine.pk, before.pk, other.pk})
        self.assertEqual(set(cells.values()), {""})
        self.assertEqual({n for n, _ in self.cells("/week?day=2027-05-09")}, {mine.pk, before.pk})
        self.send(do=f"drop-{other.pk}")
        self.assertEqual({number for number, _ in self.cells()}, {mine.pk, before.pk})
        for number, reason in (
            ("", "Enter the number"),
            ("999", "no task 999"),
            ("x", "number of a task"),
        ):
            self.assertRefused(self.send(do="add-row", task_number=number), reason, 422)
        self.assertRefused(
            self.send(do="add-row", task_number=other.pk, client=self.guest), "no task", 422
        )
        answer = self.send(do="add-row", task_number=mine.pk, client=self.rita)
        self.assertRefused(answer, "one of them", 422)

    def test_typing(self):
        a, b = self.new_task(), self.new_task("ROOF")
        self.assertRedirects(
            self.send({(a, 10): "1:30", (b, 10): "90m", (a, 14): "2,25", (b, 11): ""}),
            "/week?day=2027-05-10",
        )
        self.assertEqual(self.texts(self.wim, "/week", "row-sum"), ["1:30", "3:45"])
        self.assertEqual(
            self.texts(self.wim, "/week", "day-sum"), ["3:00", *["0:00"] * 3, "2:15", *["0:00"] * 2]
        )
        self.assertEqual(self.texts(self.wim, "/week", "week-sum"), ["5:15"])
        self.send({(a, 10): "0", (b, 10): "", (a, 14): "3"})
        self.assertEqual(
            [(e.time, e.version, e.kind.name) for e in Entry.objects.all()],
            [("3:00", 2, "planning")],
        )
        self.assertEqual(EntryChange.objects.count(), 6)

    def test_all_or_nothing(self):
        a, b = self.new_task(), self.new_task()
        answer = self.send(
            {(a, 10): "1:30", (b, 10): "x", (b, 15): "1", (a, 11): "23", (b, 11): "2"}
        )
        for reason in ("Nothing is saved", "“x”", "future", "25:00"):
            self.assertRefused(answer, reason, 422)
        self.assertFalse(Entry.objects.exists())
        page = answer.content.decode()
        self.assertIn(
            'value="x" maxlength="20" aria-label="Task %d, Monday 2027-05-10" aria-invalid' % b.pk,
            page,
        )
        self.assertIn('value="1:30"', page)
        # Hours can move from one task to the other on a full day.
        self.send({(a, 11): "20", (b, 11): "4"})
        self.assertEqual(self.send({(a, 11): "4", (b, 11): "20"}).status_code, 302)

    def test_several_entries(self):
        a, b = self.new_task(), self.new_task()
        self.entered(a, "1")
        self.entered(a, "2")
        self.assertEqual(self.cells()[a.pk, 14], "3:00")
        self.assertEqual(self.send({(a, 14): "3.0", (b, 14): "1"}).status_code, 302)
        for text in ("4", ""):
            answer = self.send({(a, 14): text, (b, 14): "2"})
            self.assertRefused(answer, "which one", 422)
        self.assertEqual(sum(e.minutes for e in Entry.objects.all()), 240)

    def test_old_page_undoes_nothing(self):
        a, b = self.new_task(), self.new_task()
        self.entered(a, "1")
        seen = self.seen()
        self.edit(Entry.objects.get(), time="2")
        self.assertEqual(self.send({(a, 14): "1:00", (b, 14): "1"}, seen=seen).status_code, 302)
        self.assertEqual(Entry.objects.get(task=a).time, "2:00")
        answer = self.send({(a, 14): "1:15", (b, 14): "1:00"}, seen=seen)
        self.assertRefused(answer, "2:00 now", 422)
        self.assertIn('value="1:15"', answer.content.decode())
        for nonsense in ("[]", "{", '{"x": 1}', '{"1-2027-99-99": 2}'):
            self.assertEqual(
                self.send({(a, 14): "2:00"}, seen=nonsense).status_code in (302, 422), True
            )

    def test_what_was_typed_stays_when_a_row_is_added(self):
        a, b = self.new_task(assignee=self.user("wim").pk), self.new_task()
        answer = self.send({(a, 14): "1:15"}, do="add-row", task_number=b.pk, seen=self.seen())
        self.assertContains(answer, 'value="1:15"')
        self.assertContains(answer, "data-unsaved")
        self.assertFalse(Entry.objects.exists())
        self.assertIn((b.pk, 14), self.cells())

    def test_strange_addresses(self):
        for day in ("x", "0001-01-01", "9999-12-31", "2027-02-30", ""):
            self.assertContains(self.wim.get(f"/week?day={day}"), 'data-day="2027-05-14"')
        self.assertContains(self.wim.get("/week?day=0001-01-09"), 'data-testid="week-sum"')


class ClockTest(HoursTest):
    def start(self, task, client=None):
        return (client or self.wim).post(f"/t/{task.pk}/clock")

    def stop(self, **entries):
        return self.wim.post("/clock/stop", entries)

    def test_start_and_stop(self):
        a, b = self.new_task(), self.new_task("ROOF")
        self.assertEqual(self.count(self.wim, "/projects", "stop-clock"), 0)
        self.start(a)
        for page in ("/projects", "/week", f"/t/{b.pk}", "/calendar", "/nothing", "/people"):
            self.assertEqual(self.count(self.wim, page, "stop-clock"), 1, page)
        self.assertEqual(self.count(self.admin, "/projects", "stop-clock"), 0)
        self.now += timedelta(minutes=10, seconds=1)
        self.start(a)  # it runs already
        self.assertFalse(Entry.objects.exists())
        self.start(b)
        self.assertEqual((Entry.objects.get().time, Entry.objects.get().task), ("0:11", a))
        self.now += timedelta(hours=13)
        self.assertRedirects(self.stop(next="/p/HALL"), "/p/HALL")
        self.assertRedirects(self.stop(next="https://example.com"), "/week")
        found = [(e.task_id, e.day.day, e.time) for e in Entry.objects.order_by("pk")]
        self.assertEqual(found, [(a.pk, 14, "0:11"), (b.pk, 14, "11:50"), (b.pk, 15, "1:11")])
        self.assertFalse(Clock.objects.exists())
        self.assertRefused(self.start(a, self.rita), "workers", 403)

    def test_old_page_does_not_stop_another_clock(self):
        a, b = self.new_task(), self.new_task()
        self.start(a)
        old = Clock.objects.get().pk
        self.start(b)
        self.stop(clock=old)
        self.assertEqual(Clock.objects.get().task, b)
        self.stop(clock=Clock.objects.get().pk)
        self.assertEqual(Entry.objects.count(), 2)

    def test_full_day(self):
        a, b = self.new_task(), self.new_task()
        self.entered(a, "23:55")
        self.start(a)
        self.now += timedelta(minutes=6)
        for answer in (self.stop(), self.start(b)):
            self.assertRefused(answer, "24", 422)
            self.assertContains(answer, 'data-testid="stop-clock"', status_code=422)
        self.assertEqual(Clock.objects.get().task, a)
        self.wim.post("/clock/drop")
        self.assertEqual((Clock.objects.count(), Entry.objects.count()), (0, 1))

    def test_with_months(self):
        task = self.new_task()
        self.entered(task)
        self.start(task)
        self.assertRefused(self.wim.post("/months/2027-05/hand-in"), "clock is running", 422)
        self.stop()
        self.hand_in(self.wim)
        self.assertRefused(self.start(task), "handed in May 2027", 422)


class MonthTest(HoursTest):
    def rows(self, client=None, page="/months"):
        page = (client or self.wim).get(page).content.decode()
        found = {}
        for month, row in re.findall(r'data-month="([^"]*)">(.*?)</tr>', page, re.DOTALL):
            names = ("state", "due-hours", "worked", "balance")
            found[month] = [re.search(rf'data-testid="{n}">([^<]*)<', row)[1] for n in names]
        return found

    def week_hours(self, name, hours, day, client=None):
        address = f"/people/{self.user(name).pk}/week-hours"
        return (client or self.admin).post(address, {"week_hours": hours, "valid_from": day})

    def test_the_way_of_a_month(self):
        roof, hall = self.new_task("ROOF"), self.new_task()
        entry = self.entered(roof)
        self.assertEqual(self.rows(), {"2027-05": ["open", "0:00", "1:30", "–"]})
        self.assertRefused(self.wim.post("/months/2027-04/hand-in"), "nothing to hand in", 422)
        self.hand_in(self.wim)
        self.assertRefused(self.wim.post("/months/2027-05/hand-in"), "already", 422)
        self.assertEqual(self.count(self.wim, "/months", "hand-in"), 0)
        self.assertEqual(self.count(self.wim, f"/t/{roof.pk}", "edit-time"), 0)
        self.assertEqual(self.count(self.rita, f"/t/{roof.pk}", "edit-time"), 1)
        for answer in (
            self.enter(hall),
            self.edit(entry, time="2"),
            self.remove(entry),
            self.wim.post("/week", {"day": "2027-05-14", f"cell-{hall.pk}-2027-05-14": "1"}),
        ):
            self.assertRefused(answer, "You have handed in May 2027", 422)
        # A manager can still correct it.
        self.assertEqual(
            self.edit(entry, self.rita, time="2", for_person=entry.user_id).status_code, 302
        )
        # Only a manager of a project with hours in this month judges it.
        self.assertEqual(self.wim.get("/approve").status_code, 403)
        self.assertEqual(self.count(self.guest, "/approve", "month-row"), 0)
        self.assertEqual(self.approve(self.guest, "wim").status_code, 403)
        self.assertEqual(self.approve(self.wim, "wim").status_code, 403)
        self.assertEqual(self.count(self.rita, "/approve", "month-row"), 1)
        month = Month.objects.get()
        self.assertRefused(self.rita.post(f"/approve/{month.pk}/give-back"), "reason", 422)
        self.assertRedirects(self.approve(self.rita, "wim", way="/give-back"), "/approve")
        for page in ("/months", "/week"):
            self.assertContains(self.wim.get(page), "Friday is missing")
        entry.refresh_from_db()
        self.assertEqual(self.edit(entry, time="1:45").status_code, 302)
        self.hand_in(self.wim)
        self.assertNotContains(self.wim.get("/months"), "Friday is missing")
        answer = self.rita.post(f"/approve/{month.pk}", {"round": 1})
        self.assertRefused(answer, "handed in again", 422)
        self.assertRedirects(self.approve(self.rita, "wim"), "/approve")
        self.assertEqual(self.rows()["2027-05"][0], "approved")
        entry.refresh_from_db()
        for client in (self.wim, self.rita, self.admin):
            self.assertRefused(self.edit(entry, client, time="3"), "is approved", 422)
            self.assertRefused(self.remove(entry, client), "approved", 422)
            self.assertEqual(self.count(client, f"/t/{roof.pk}", "delete-time"), 0)
        self.assertRefused(
            self.enter(roof, client=self.rita, person="wim"), "of wim is approved", 422
        )
        self.assertEqual(self.approve(self.admin, "wim", way="/give-back").status_code, 403)
        # It can't be moved there from another month either.
        april = self.entered(roof, day="2027-04-30")
        self.assertRefused(self.edit(april, self.rita, day="2027-05-01"), "approved", 422)

    def test_own_month(self):
        roof = self.new_task("ROOF")
        for client in (self.rita, self.admin):
            self.entered(roof, client=client)
            self.hand_in(client)
        self.assertRefused(self.approve(self.rita, "rita"), "their own", 403)
        self.assertRefused(self.approve(self.rita, "rita", way="/give-back"), "their own", 403)
        self.assertEqual(self.count(self.rita, "/approve", "month-row"), 1)
        self.assertRefused(
            self.edit(Entry.objects.get(user=self.user("admin")), self.admin, time="2"),
            "handed in",
            422,
        )
        self.assertEqual(self.count(self.admin, "/approve", "month-row"), 2)
        self.assertRedirects(self.approve(self.admin, "admin"), "/approve")

    def test_overtime(self):
        # May 2027 has 21 days from Monday to Friday, April 22, March 23
        task = self.new_task()
        Holiday.objects.create(day=date(2027, 5, 6), name="Ascension")
        Holiday.objects.create(day=date(2027, 5, 8), name="a Saturday")
        self.assertEqual(self.week_hours("wim", "38,5", "2027-03-15").status_code, 302)  # 13 days
        self.week_hours("wim", "20:00", "2027-04-26")  # 17 days with 7:42, 5 with 4:00
        self.entered(task, "8", "2027-03-12")  # before the first setting
        self.entered(task, "10", "2027-03-15")
        self.entered(task, "20", "2027-05-03")
        self.assertEqual(
            self.rows(),
            {
                "2027-05": ["open", "80:00", "20:00", "-301:00"],
                "2027-04": ["open", "150:54", "0:00", "-241:00"],
                "2027-03": ["open", "100:06", "18:00", "-90:06"],
            },
        )
        self.assertEqual(
            self.rows(self.admin, f"/months?person={self.user('wim').pk}"), self.rows()
        )
        self.assertEqual(self.wim.get(f"/months?person={self.user('wim').pk}").status_code, 403)

    def test_odd_fifths_are_not_lost(self):
        self.week_hours("wim", "0:01", "2027-04-01")
        self.assertEqual(self.rows()["2027-04"][1], "0:04")  # 22 fifths of a minute

    def test_settings(self):
        self.assertEqual(self.week_hours("wim", "40", "2027-05-01", self.wim).status_code, 403)
        for hours, day, reason in (
            ("x", "2027-05-01", "like"),
            ("40", "", "Enter the day"),
            ("169", "2027-05-01", "168"),
            ("40", "0207-01-01", "right"),
        ):
            self.assertRefused(self.week_hours("wim", hours, day), reason, 422)
        self.week_hours("wim", "40", "2027-05-01")
        self.week_hours("wim", "38:30", "2027-05-01")
        self.week_hours("wim", "10", "2028-01-01")
        self.assertEqual([s.time for s in WeekHours.objects.all()], ["38:30", "10:00"])
        page = self.admin.get("/people").content.decode()
        self.assertIn('name="week_hours" value="38:30"', page)
        setting = WeekHours.objects.first()
        self.admin.post(f"/people/{setting.user_id}/week-hours/{setting.pk}/remove")
        self.assertEqual(self.rows(), {})  # the other one begins later

    def test_missing(self):
        task = self.new_task()
        self.entered(task, day="2027-04-30")
        self.entered(task, client=self.guest)  # this month doesn't matter
        self.week_hours("rita", "40", "2027-04-30")
        self.assertRefused(self.wim.get("/missing"), "managers", 403)
        page = self.guest.get("/missing").content.decode()
        self.assertEqual(
            re.findall(r'person-row">\s*<td class="main">(\w+)', page), ["rita", "wim"]
        )
        self.hand_in(self.wim, "2027-04")
        self.assertEqual(self.count(self.rita, "/missing", "person-row"), 1)
        self.approve(self.admin, "wim", "2027-04", way="/give-back")
        self.assertEqual(self.count(self.rita, "/missing", "person-row"), 2)


class ReportTest(HoursTest):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.new_task(title="=1+1"), self.new_task("ROOF", title="Oak beam")
        self.entered(self.a, "1:30", "2027-04-30")
        self.entered(self.a, "0:20")
        self.entered(self.b, "2:00", work_kind=self.planning.pk)
        self.entered(self.b, "4:00", client=self.rita)
        self.entered(self.a, "8:00", client=self.guest)

    def table(self, client, query):
        """{(name in data-row, name in data-across): text}, with "sum" for the sums"""
        page = client.get(f"/hours?{query}").content.decode()
        found = {}
        for name, attributes, text in re.findall(
            r'data-testid="(sum-[a-z]+)"([^>]*)>([^<]*)<', page
        ):
            keys = dict(re.findall(r'data-(row|across)="([^"]*)"', attributes))
            self.assertNotIn((keys.get("row"), keys.get("across")), found)
            found[keys.get("row", "sum"), keys.get("across", "sum")] = text
        return found

    def test_who_sees_what(self):
        for client, expected in (
            (self.wim, {"wim": "3:50"}),
            (self.rita, {"rita": "4:00", "wim": "2:00"}),
            (self.guest, {"guest": "8:00", "wim": "1:50"}),
            (self.admin, {"guest": "8:00", "rita": "4:00", "wim": "3:50"}),
        ):
            table = self.table(client, "rows=person&across=kind")
            self.assertEqual(
                {r: t for (r, c), t in table.items() if c == "sum" and r != "sum"}, expected
            )

    def test_tables(self):
        self.assertEqual(
            self.table(self.wim, "from=2027-04-01&to=2027-05-31&rows=task&across=month"),
            {
                (str(self.a.pk), "2027-04"): "1:30",
                (str(self.a.pk), "2027-05"): "0:20",
                (str(self.b.pk), "2027-04"): "0:00",
                (str(self.b.pk), "2027-05"): "2:00",
                (str(self.a.pk), "sum"): "1:50",
                (str(self.b.pk), "sum"): "2:00",
                ("sum", "2027-04"): "1:30",
                ("sum", "2027-05"): "2:20",
                ("sum", "sum"): "3:50",
            },
        )
        table = self.table(self.admin, "from=2027-05-01&to=2027-05-14&rows=project&across=person")
        self.assertEqual(table["Town hall", "wim"], "0:20")
        self.assertEqual(table["Roof", "guest"], "0:00")
        self.assertEqual(table["sum", "sum"], "14:20")
        self.assertEqual(self.table(self.wim, "")["wim", "sum"], "2:20")  # this month

    def test_same_names(self):
        Project.objects.update(name="House")
        client = self.sign_up("wim2")
        user = self.user("wim2")
        user.name = "wim"
        user.save()
        self.hall.memberships.create(user=user, role="worker")
        self.entered(self.a, "1", client=client)
        table = self.table(self.admin, "rows=project&across=person")
        self.assertEqual(table["House (HALL)", "wim (wim2@example.org)"], "1:00")
        self.assertEqual(table["House (HALL)", "wim (wim@example.org)"], "1:50")

    def test_file(self):
        answer = self.wim.get("/hours.csv?rows=task&across=month")
        text = answer.content.decode("utf-8-sig")
        self.assertEqual(
            list(csv.reader(text.splitlines())),
            [
                ["Task", "2027-04", "2027-05", "Sum"],
                [f"{self.a.pk} =1+1", "1.50", "0.33", "1.83"],
                [f"{self.b.pk} Oak beam", "0.00", "2.00", "2.00"],
                ["Sum", "1.50", "2.33", "3.83"],
            ],
        )
        self.assertIn("attachment", answer["Content-Disposition"])

    def test_refused(self):
        for query, reason in (
            ("rows=task&across=task", "different"),
            ("rows=x&across=task", "Rows"),
            ("from=2027-05-02&to=2027-05-01", "ends before"),
            ("from=May", "2027-05-14"),
        ):
            for page in ("/hours", "/hours.csv"):
                self.assertRefused(self.wim.get(f"{page}?{query}"), reason, 422)

    def test_empty(self):
        Entry.objects.all().delete()
        Task.objects.all().delete()
        self.assertContains(self.wim.get("/hours"), "no hours")
