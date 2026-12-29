"""Meetings, series, minutes, decisions. Run: ./test.sh

May 2027: the Mondays are the 3rd, 10th, 17th, 24th and 31st."""

import re
from datetime import date, timedelta
from html import unescape

from django.test import Client
from django.utils import timezone

from custom.models import TaskType
from meetings.days import days_of_series
from meetings.models import Entry, LeftOut, Meeting, Point
from projects.models import Holiday, Project
from tasks.models import Task

from .test_structure import StructureTest, day


class MeetingTest(StructureTest):
    def setUp(self):
        super().setUp()
        self.mara, self.olaf = self.sign_up("mara"), self.sign_up("olaf")
        self.join(self.hall, "mara", "manager")
        self.join(self.hall, "olaf", "worker")

    def pks(self, *names):
        return [name if name.isdigit() else str(self.user(name).pk) for name in names]

    def send(self, client=None, project="HALL", person=(), **fields):
        entries = {
            "title": "Site meeting", "day": day(3), "begin": "9:00", "minutes": "60",
            "repeat": "none", "person": self.pks(*person),
        }  # fmt: skip
        return (client or self.wim).post(f"/p/{project}/meetings", entries | fields)

    def make(self, *args, **fields):
        """All meetings that came out"""
        known = set(Meeting.objects.values_list("pk", flat=True))
        answer = self.send(*args, **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return list(Meeting.objects.exclude(pk__in=known))

    def weekly(self, until=31, **fields):
        return self.make(repeat="every week", until=day(until), **fields)

    def edit_meeting(self, meeting, client=None, **fields):
        m = Meeting.objects.get(pk=meeting.pk)
        people = list(m.participants.all())
        entries = {
            "title": m.title, "day": m.day, "begin": f"{m.begin:%H:%M}", "minutes": m.minutes,
            "place": m.place, "version": m.version,
            "guests": "\r\n".join(one.guest for one in people if one.guest),
            "person": [one.user_id for one in people if one.user_id],
        }  # fmt: skip
        return (client or self.wim).post(f"/meeting/{m.pk}", entries | fields)

    def post(self, meeting, address, client=None, **fields):
        return (client or self.wim).post(f"/meeting/{meeting.pk}/{address}", fields)

    def done(self, *args, **fields):
        answer = self.post(*args, **fields)
        self.assertIn(answer.status_code, (204, 302), self.error(answer))
        return answer

    def point(self, meeting, title="Roof", minutes="10", **fields):
        self.done(meeting, "points", point_title=title, point_minutes=minutes, **fields)
        return Point.objects.latest("pk")

    def text(self, meeting, point, text, client=None, **fields):
        return self.post(meeting, f"points/{point.root}", client, point_text=text, **fields)

    def entry(self, meeting, point, kind, text="Something", client=None, **fields):
        answer = self.post(
            meeting, f"points/{point.root}", client,
            point_text=self.now(meeting, point), add_entry="1", entry_kind=kind, entry_text=text, **fields,
        )  # fmt: skip
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Entry.objects.latest("pk")

    def now(self, meeting, point):
        """The text that is there: a point that was only taken over has none"""
        point = Point.objects.filter(meeting=meeting, root=point.root).first()
        return point.text if point else ""

    def decide(self, meeting, point, text="Yes", replaces=""):
        return self.entry(meeting, point, "decision", text, replaces=replaces)

    def to_do(self, meeting, point, text="Order tiles", who="olaf", due=20):
        return self.entry(
            meeting, point, "to do", text, entry_person=self.pks(who)[0], entry_due=day(due)
        )

    def rows(self, meeting, client=None, testid="point-row", tag="article"):
        page = (client or self.wim).get(f"/meeting/{meeting.pk}").content.decode()
        found = re.findall(rf'<{tag}[^>]*data-testid="{testid}".*?</{tag}>', page, re.DOTALL)
        return [" ".join(unescape(re.sub("<[^>]+>", " ", row)).split()) for row in found]

    def agenda(self, meeting):
        page = self.wim.get(f"/meeting/{meeting.pk}").content.decode()
        return [
            unescape(t)
            for t in re.findall(r"<h3>(.*?)(?: <span.*?)?</h3>", re.sub("</?a[^>]*>", "", page))
        ]

    def days_in(self, project="HALL"):
        return self.on_page(f"/p/{project}/meetings", "day")


class MeetingsTest(MeetingTest):
    def test_making_one(self):
        (m,) = self.make(
            person=["wim", "rita"], guests=" Ann  Lee \r\n\r\nann lee\r\nBob", place="Hut"
        )
        self.assertEqual(
            [one.name for one in m.participants.all()], ["wim", "rita", "Ann Lee", "Bob"]
        )
        self.assertEqual(self.days_in(), [day(3)])
        self.assertIn(self.on_page(f"/meeting/{m.pk}", "place", self.guest), [["Hut"]])
        for fields, reason in (
            ({"title": ""}, "needs a title"),
            ({"day": "3.5.2027"}, "2027-05-14"),
            ({"day": "0207-05-03"}, "year of"),
            ({"begin": "25:00"}, "9:30"),
            ({"minutes": "0"}, "1 to 1440"),
            ({"repeat": "every week"}, "until when"),
            ({"repeat": "every week", "until": day(1)}, "before the first"),
            ({"repeat": "every week", "until": "2035-01-01"}, "five years"),
            ({"person": ["9999"]}, "of this project"),
            ({"person": ["guest"]}, "of this project"),
        ):
            self.refuse(self.send(**fields), reason)
        self.assertEqual(Meeting.objects.count(), 1)

    def test_who_can_do_it(self):
        (m,) = self.make(person=["rita"])
        for client in (self.rita, self.guest):
            self.assertEqual(self.send(client).status_code, 403)
            self.assertEqual(self.edit_meeting(m, client).status_code, 403)
            for address in ("points", "points/1", "close", "delete", "people/1", "reopen"):
                self.assertEqual(self.post(m, address, client).status_code, 403, address)
            self.assertEqual(client.get(f"/meeting/{m.pk}").status_code, 200)
        Project.objects.update(public=False)
        for address in (f"/meeting/{m.pk}", f"/meeting/{m.pk}.pdf", f"/meeting/{m.pk}.ics",
                        "/p/HALL/meetings", "/p/HALL/decisions"):  # fmt: skip
            self.assertEqual(self.guest.get(address).status_code, 404, address)
            self.assertEqual(self.rita.get(address).status_code, 200, address)

    def test_series(self):
        Holiday.objects.create(day=day(17), name="Whit Monday")
        answer = self.wim.get(self.send(repeat="every week", until=day(31)).url)
        self.assertContains(answer, "2027-05-17 (Whit Monday)")
        self.assertEqual(self.days_in(), [day(3), day(10), day(24), day(31)])
        self.assertEqual(len(self.on_page("/p/HALL/meetings", "left-out-row")), 1)
        self.assertIn("Whit Monday", self.on_page("/p/HALL/meetings", "left-out-row")[0])
        self.refuse(
            self.send(day=day(17), repeat="every 2 weeks", until=day(20)), "no meeting at all"
        )
        two = self.make(day=day(4), repeat="every 2 weeks", until=day(31))
        self.assertEqual([m.day.isoformat() for m in two], [day(4), day(18)])
        self.make(day=day(17))  # alone it is allowed, and the page says it
        self.assertContains(
            self.wim.get(f"/meeting/{Meeting.objects.latest('pk').pk}"), "is a holiday"
        )

    def test_every_month(self):
        def days(first, until):
            found = days_of_series(
                date.fromisoformat(first), "every month", date.fromisoformat(until)
            )
            return [one.isoformat() for one in found]

        self.assertEqual(
            days("2027-05-10", "2027-09-13"),
            ["2027-05-10", "2027-06-14", "2027-07-12", "2027-08-09", "2027-09-13"],
        )
        self.assertEqual(
            days("2027-11-01", "2028-02-06"), ["2027-11-01", "2027-12-06", "2028-01-03"]
        )
        # The fifth Monday, or the last one
        self.assertEqual(
            days("2027-05-31", "2027-08-31"),
            ["2027-05-31", "2027-06-28", "2027-07-26", "2027-08-30"],
        )

    def test_clash(self):
        def told(**fields):
            page = self.wim.get(self.send(**fields).url).content.decode()
            found = re.findall(r'data-testid="clash">(.*?)</p>', page, re.DOTALL)
            return unescape(found[0]) if found else None

        secret = Project.objects.create(key="SEC", name="Vault", public=False)
        self.join(secret, "olaf", "worker")
        self.join(secret, "rita", "reader")
        (hidden,) = self.make(self.olaf, "SEC", title="Secret talk", person=["olaf", "rita"])
        self.assertIsNone(told(person=["wim", "olaf"], begin="10:00"))  # right after it
        self.assertIsNone(told(person=["olaf"], begin="8:00"))
        text = told(person=["wim", "olaf", "rita"], begin="09:59")
        self.assertIn("olaf", text)
        self.assertIn("rita", text)
        self.assertIn("“Site meeting” (Town hall, 2027-05-03 10:00)", text)
        self.assertNotIn("Secret", text)
        self.assertNotIn("Vault", text)
        last = Meeting.objects.latest("pk")
        self.assertIn("olaf", self.on_page(f"/meeting/{last.pk}", "clash")[0])
        self.assertIn("Secret talk", self.on_page(f"/meeting/{last.pk}", "clash", self.olaf)[0])
        # After midnight, and whoever doesn't come
        self.make(person=["mara"], day=day(5), begin="23:30", minutes="90")
        self.assertIn("mara", told(person=["mara"], day=day(6), begin="0:30"))
        self.done(hidden, "answer", self.rita, answer="no")
        self.make(day=day(18), begin="6:00", person=["rita"])
        text = told(person=["rita"], day=day(4), begin="6:30", repeat="every week", until=day(25))
        self.assertIn("rita already has another meeting at that time: 2027-05-18: “Site", text)
        self.assertNotIn("2027-05-04", text)

    def test_answers_and_who_was_there(self):
        (m,) = self.make(person=["wim", "rita"], guests="Bob")
        self.refuse(self.post(m, "answer", self.rita, answer=""), "Choose yes, no or maybe")
        self.done(m, "answer", self.rita, answer="maybe")
        self.refuse(self.post(m, "answer", self.olaf, answer="yes"), "Only people who take part")
        self.assertEqual(self.on_page(f"/meeting/{m.pk}", "answer", self.olaf), [])
        rita, bob = m.participants.all()[1:]
        self.assertEqual(rita.answer, "maybe")
        self.done(m, f"people/{bob.pk}", **{"was-there": "1"})
        self.assertEqual([one.was_there for one in m.participants.all()], [False, False, True])
        self.edit_meeting(m, person=self.pks("rita", "olaf"))
        self.assertEqual(
            [(one.name, one.answer, one.was_there) for one in m.participants.all()],
            [("rita", "maybe", False), ("Bob", "", True), ("olaf", "", False)],
        )

    def test_nobody_saves_over_a_newer_state(self):
        (m,) = self.make()
        self.edit_meeting(m, place="Hut")
        self.refuse(self.edit_meeting(m, place="", version=1), "somebody else", status=409)
        self.assertEqual(Meeting.objects.get().place, "Hut")

    def test_deleting(self):
        a, b, c, d, e = self.weekly()
        self.point(b)
        self.done(c, "delete")
        self.assertEqual(self.days_in(), [day(3), day(10), day(24), day(31)])
        self.text(d, self.point(d), "Begun")
        self.refuse(self.post(d, "delete"), "minutes already")
        self.done(b, "delete", for_later="1")
        self.assertEqual(self.days_in(), [day(3), day(24)])


class SeriesTest(MeetingTest):
    """Changing this one and all later ones"""

    def later(self, meeting, **fields):
        answer = self.edit_meeting(meeting, for_later="on", **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return answer

    def values(self, name):
        return [getattr(m, name) for m in Meeting.objects.all()]

    def test_one_or_all_later_ones(self):
        a, b, c, d, e = self.weekly(person=["wim"], place="Hut")
        self.edit_meeting(d, title="Special", person=self.pks("wim", "olaf"))
        self.later(b, place="Yard", person=self.pks("rita"), guests="Bob")
        self.assertEqual(self.values("place"), ["Hut", "Yard", "Yard", "Yard", "Yard"])
        self.assertEqual(self.values("title")[3], "Special")
        self.assertEqual([one.name for one in c.participants.all()], ["rita", "Bob"])
        self.assertEqual([one.name for one in d.participants.all()], ["olaf", "rita", "Bob"])

    def test_those_with_minutes_stay(self):
        a, b, c, d, e = self.weekly()
        self.text(c, self.point(c), "Begun")
        self.later(b, place="Yard", day=day(11))
        self.assertEqual(self.values("place"), ["", "Yard", "", "Yard", "Yard"])
        self.assertEqual([one.day for one in self.values("day")], [3, 11, 17, 25, 1])
        page = self.wim.get(self.later(c, title="New").url)
        self.assertContains(page, "stays as it is")
        self.assertEqual(self.values("title"), ["Site meeting"] * 3 + ["New"] * 2)
        self.edit_meeting(c, title="Alone")
        self.assertEqual(self.values("title")[2], "Alone")

    def test_another_day_and_the_holidays(self):
        Holiday.objects.create(day=day(17), name="Whit Monday")
        Holiday.objects.create(day=day(25), name="Fair")
        a, b, d, e = self.weekly(person=["wim"])
        point = self.point(d, "Prepared")
        page = self.wim.get(self.later(b, day=day(11), begin="8:00").url)
        self.assertContains(page, "2027-05-25 (Fair)")
        self.assertContains(page, "No holiday any more")
        self.assertEqual(self.days_in(), [day(3), day(11), day(18), "2027-06-01"])
        self.assertEqual([one.day.isoformat() for one in LeftOut.objects.all()], [day(25)])
        back = Meeting.objects.get(day=day(18))
        self.assertEqual((f"{back.begin:%H:%M}", back.participants.count()), ("08:00", 1))
        # What was prepared for the day that is left out isn't lost.
        self.assertEqual(
            Point.objects.get(pk=point.pk).meeting, Meeting.objects.get(day="2027-06-01")
        )
        self.assertEqual(self.agenda(back), [])

    def test_another_weekday_in_the_month(self):
        self.make(day=day(10), repeat="every month", until="2027-08-31")
        self.later(Meeting.objects.first(), day=day(11))
        self.assertEqual(self.days_in(), [day(11), "2027-06-08", "2027-07-13", "2027-08-10"])

    def test_one_that_was_moved_alone(self):
        a, b, c, d, e = self.weekly()
        self.edit_meeting(b, day=day(12))
        self.later(b, day=day(13))
        self.assertEqual(self.days_in(), [day(3), day(13), day(20), day(27), "2027-06-03"])


class AgendaTest(MeetingTest):
    def begins(self, meeting):
        return self.on_page(f"/meeting/{meeting.pk}", "begins")

    def test_times_and_order(self):
        (m,) = self.make(person=["olaf"], guests="Bob")
        a, b = self.point(m, "A", "25"), self.point(m, "B", "", presenter="guest:Bob")
        c = self.point(m, "C", "35", presenter=self.pks("olaf")[0])
        self.assertEqual(self.begins(m), ["09:00", "09:25", "09:25"])
        self.assertEqual(self.on_page(f"/meeting/{m.pk}", "too-long"), [])
        self.done(m, f"points/{c.root}/up")
        self.done(m, f"points/{c.root}/up")
        self.done(m, f"points/{c.root}/up")
        self.assertEqual(self.agenda(m), ["C", "A", "B"])
        self.point(m, "D", "15")
        self.assertIn("15 minutes", self.on_page(f"/meeting/{m.pk}", "too-long")[0])
        self.done(m, f"points/{b.root}/edit", point_title="Bb", point_minutes="5", presenter="")
        self.done(m, f"points/{a.root}/remove")
        self.assertEqual(self.agenda(m), ["C", "Bb", "D"])
        self.assertEqual(self.begins(m), ["09:00", "09:35", "09:40"])
        self.refuse(self.post(m, "points", point_title=""), "needs a title")
        self.refuse(self.post(m, "points", point_title="x", point_minutes="-1"), "0 to 1440")
        self.refuse(self.post(m, "points", point_title="x", presenter="77"), "from the list")

    def test_a_task_as_a_point(self):
        (m,) = self.make()
        inner = self.new_task("ROOF", title="Hidden beam")
        self.refuse(self.post(m, "points", task_number="999"), "no task 999")
        self.refuse(self.post(m, "points", task_number=inner.pk, point_title="x"), "not both")
        self.done(m, "points", task_number=f"#{inner.pk}")
        self.refuse(self.post(m, "points", task_number=inner.pk), "already")
        self.change(inner, title="Steel beam", status="in progress")
        self.assertIn("Steel beam in progress", self.rows(m)[0])
        self.refuse(self.admin.post(f"/t/{inner.pk}/delete"), "belongs to a meeting")
        Project.objects.filter(key="ROOF").update(public=False)
        self.refuse(self.post(m, "points", self.olaf, task_number=inner.pk), "no task")
        self.assertNotIn("beam", self.rows(m, self.olaf)[0])
        self.done(m, "close")
        self.change(inner, status="waiting")
        self.assertIn("when the minutes were closed: “Steel beam”, in progress", self.rows(m)[0])
        self.assertNotIn("beam", self.rows(m, self.olaf)[0])

    def test_taken_over(self):
        a, b, c, d, e = self.weekly()
        self.point(b, "Own")
        one, two = self.point(a, "One"), self.point(a, "Two", presenter=self.pks("olaf")[0])
        self.assertEqual(self.agenda(b), ["One", "Two", "Own"])
        self.assertIn("olaf, taken over from 2027-05-03", self.rows(b)[1])
        self.done(a, f"points/{one.root}/dealt-with", **{"dealt-with": "1"})
        self.assertEqual(self.agenda(b), ["Two", "Own"])
        self.assertEqual(Point.objects.count(), 3)  # looking at it writes nothing
        # Also over a meeting that nobody has looked at, and when one is deleted.
        self.assertEqual(self.agenda(e), ["Two", "Own"])
        self.done(b, "delete")
        self.assertEqual(self.agenda(c), ["Two"])
        self.done(c, f"points/{two.root}/up")
        self.done(a, f"points/{two.root}/dealt-with", **{"dealt-with": "1"})
        self.assertEqual(self.agenda(c), [])
        self.done(a, f"points/{two.root}/dealt-with", **{"dealt-with": "0"})
        self.text(c, two, "Talked about it")
        self.done(a, f"points/{two.root}/dealt-with", **{"dealt-with": "1"})
        self.assertEqual(self.agenda(c), ["Two"])  # what is written there stays
        self.done(d, f"points/{two.root}/remove")
        self.assertEqual(self.agenda(d), [])
        self.assertEqual(self.agenda(e), [])
        self.assertEqual(self.agenda(c), ["Two"])

    def test_closed_minutes_take_nothing_over(self):
        a, b, *_ = self.weekly()
        self.point(a, "One")
        self.done(b, "close")
        self.point(a, "Late")
        self.assertEqual(self.agenda(b), ["One"])
        self.assertEqual(self.agenda(self.weekly()[1]), [])  # another series

    def test_still_to_do(self):
        a, b, c, d, e = self.weekly()
        point = self.point(a)
        first = self.to_do(a, point, "Tiles")
        self.to_do(a, point, "Pipes", due=6)
        third = self.to_do(b, point, "Paint", due=30)
        self.done(a, f"entries/{first.pk}/task")
        self.assertEqual(self.rows(a, testid="open-row", tag="div"), [])
        page = self.on_page(f"/meeting/{c.pk}", "status")
        self.assertEqual(page, ["open, not a task yet", "new", "open, not a task yet"])
        task = Entry.objects.get(pk=first.pk).task
        self.change(task, status="in progress")
        self.assertIn("in progress", self.on_page(f"/meeting/{b.pk}", "status"))
        self.change(task, status="done")
        self.assertEqual(len(self.on_page(f"/meeting/{c.pk}", "status")), 2)
        self.assertEqual(third.point.meeting, b)


class MinutesTest(MeetingTest):
    def setUp(self):
        super().setUp()
        (self.m,) = self.make(person=["wim", "rita", "olaf"], guests="Bob")
        self.p = self.point(self.m)

    def test_text(self):
        page = self.wim.get(f"/meeting/{self.m.pk}").content.decode()
        seen = re.search(r'name="seen" value="(\w+)"', page)[1]
        self.text(self.m, self.p, "First\r\nSecond ", seen=seen)
        self.assertEqual(Point.objects.get().text, "First\nSecond")
        self.assertEqual(Meeting.objects.get().writer.name, "wim")
        answer = self.text(self.m, self.p, "Other", self.olaf, seen=seen)
        self.refuse(answer, "somebody else has changed the text")
        self.assertContains(answer, "Other", status_code=422)
        # Not changed on the old page: then an entry can be added, and the text stays.
        fields = {"add_entry": "1", "entry_kind": "information", "entry_text": "x", "seen": seen}
        self.assertEqual(self.text(self.m, self.p, "", self.olaf, **fields).status_code, 302)
        self.assertEqual(Point.objects.get().text, "First\nSecond")
        seen = re.search(r'name="seen" value="(\w+)"', answer.content.decode())[1]
        self.assertEqual(self.text(self.m, self.p, "Both", self.olaf, seen=seen).status_code, 302)
        # What is typed for an entry isn't lost when only the text is saved.
        answer = self.text(self.m, self.p, "New", entry_kind="information", entry_text="Typed")
        self.assertContains(answer, "isn&#x27;t added yet")
        self.assertContains(answer, "Typed</textarea>")
        self.assertEqual((Point.objects.get().text, Entry.objects.count()), ("New", 1))

    def test_entries(self):
        for fields, reason in (
            ({"entry_text": ""}, "Write the information"),
            ({"entry_kind": "to do"}, "who has to do it"),
            ({"entry_kind": "to do", "entry_person": self.pks("olaf")[0]}, "last day"),
            ({"entry_due": day(5)}, "Only something to do"),
            ({"replaces": "D-1"}, "Only a decision"),
            ({"entry_kind": "decision", "replaces": "D-1"}, "no decision D-1"),
            ({"entry_kind": "decision", "replaces": "first"}, "like D-1"),
        ):
            entries = {"entry_kind": "information", "entry_text": "x", "add_entry": "1"} | fields
            answer = self.text(self.m, self.p, "Kept", **entries)
            self.refuse(answer, reason)
            self.assertContains(answer, "Kept</textarea>", status_code=422)
        self.assertEqual(Point.objects.get().text, "")
        info, to_do = self.entry(self.m, self.p, "information"), self.to_do(self.m, self.p)
        self.done(
            self.m,
            f"entries/{to_do.pk}",
            entry_text="Tiles",
            entry_person="guest:Bob",
            entry_due=day(9),
        )
        to_do = Entry.objects.get(pk=to_do.pk)
        self.assertEqual(
            (to_do.text, to_do.person_name, to_do.due), ("Tiles", "Bob", date(2027, 5, 9))
        )
        self.done(self.m, f"entries/{info.pk}/remove")
        self.assertEqual(Entry.objects.get(), to_do)
        self.refuse(self.post(self.m, f"points/{self.p.root}/remove"), "something is written")

    def test_task_once(self):
        to_do = self.to_do(self.m, self.p, "Order\ntiles")
        self.done(self.m, f"entries/{to_do.pk}/task")
        task = Task.objects.get()
        self.assertEqual(
            (task.title, task.type.name, task.assignee.name, task.due.isoformat(), task.project),
            ("Order tiles", "Task", "olaf", day(20), self.hall),
        )
        self.assertIn("Site meeting", self.on_page(f"/t/{task.pk}", "meeting")[0])
        self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", "make-task"), [])
        self.refuse(self.post(self.m, f"entries/{to_do.pk}/task"), "already")
        self.refuse(self.post(self.m, f"entries/{to_do.pk}/remove"), "already")
        self.refuse(self.admin.post(f"/t/{task.pk}/delete"), "belongs to a meeting")
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(self.post(self.m, f"entries/{to_do.pk}/task", self.rita).status_code, 403)

    def test_task_in_german(self):
        """The type is found by its real name, whatever the language is."""
        to_do = self.to_do(self.m, self.p, "Ziegel bestellen")
        self.wim.post("/language", {"language": "de"})
        self.done(self.m, f"entries/{to_do.pk}/task")
        self.assertEqual(Task.objects.get().type.name, "Task")

    def test_task_for_somebody_who_cannot_work(self):
        to_do = self.to_do(self.m, self.p, "x" * 300, who="rita")
        self.done(self.m, "close")
        self.hall.unused_types.add(TaskType.objects.get(name="Task"))
        Project.objects.update(works_on="12345")
        Entry.objects.update(due=day(9))  # a Sunday
        self.done(self.m, f"entries/{to_do.pk}/task")  # also when the minutes are closed
        task = Task.objects.get()
        self.assertEqual((task.assignee, len(task.title), task.type.name), (None, 250, "Defect"))
        self.assertIn("To be done by rita", task.description)
        self.assertEqual(task.due.isoformat(), day(7))
        page = self.wim.get(f"/meeting/{self.m.pk}").content.decode()
        for words in ("given to nobody", "Sunday", "doesn&#x27;t use"):
            self.assertIn(words, page)

    def test_decisions(self):
        (roof,) = self.make(project="ROOF")
        one, two = self.decide(self.m, self.p, "Red tiles"), self.decide(self.m, self.p, "Oak")
        self.assertEqual(self.decide(roof, self.point(roof)).label, "D-1")
        three = self.decide(self.m, self.p, "Blue tiles", "d-1")
        entries = {"entry_kind": "decision", "entry_text": "x", "add_entry": "1"}
        self.refuse(
            self.text(self.m, self.p, "", **entries, replaces="1"), "replaced by D-3 already"
        )
        self.refuse(self.text(self.m, self.p, "", **entries, replaces="D-4"), "no decision D-4")
        for entry, number, reason in (
            (one, "D-3", "only a later"), (one, "D-1", "itself"), (two, "3", "only a later"),
        ):  # fmt: skip
            answer = self.post(self.m, f"entries/{entry.pk}", entry_text="x", replaces=number)
            self.refuse(answer, reason)
        self.refuse(self.post(self.m, f"entries/{one.pk}/remove"), "D-3 replaces it")
        address = "/p/HALL/decisions"
        self.assertEqual(self.on_page(address, "decision-number"), ["D-3", "D-2", "D-1"])
        self.assertEqual(self.on_page(address, "replaced-by"), ["D-3"])
        self.assertEqual(self.on_page(f"{address}?search=TILES", "decision-number"), ["D-3", "D-1"])
        self.assertEqual(self.on_page(f"{address}?search=red+tiles", "decision-number"), ["D-1"])
        self.assertEqual(self.on_page(f"{address}?search=d-2", "decision-number"), ["D-2"])
        self.assertEqual(self.on_page(f"{address}?search=slate", "decision-number"), [])
        self.assertIn("Site meeting", self.on_page(address, "open")[0])
        # No number is given twice.
        self.done(self.m, f"entries/{three.pk}/remove")
        self.assertEqual(self.on_page(address, "replaced-by"), [])
        self.assertEqual(self.decide(self.m, self.p, replaces="D-1").label, "D-4")

    def test_closing(self):
        self.text(self.m, self.p, "Written")
        entry = self.to_do(self.m, self.p)
        for client in (self.olaf, self.mara, self.admin):
            self.refuse(self.post(self.m, "close", client), "Only wim can close")
        self.done(self.m, "close")
        root, wim = self.p.root, self.m.participants.first().pk
        for address, fields in (
            ("", {}), ("points", {"point_title": "x"}), (f"points/{root}", {"point_text": "x"}),
            (f"points/{root}/up", {}), (f"points/{root}/edit", {"point_title": "x"}),
            (f"points/{root}/dealt-with", {"dealt-with": "1"}), (f"points/{root}/remove", {}),
            (f"people/{wim}", {"was-there": "1"}), ("answer", {"answer": "yes"}),
            (f"entries/{entry.pk}", {"entry_text": "x"}), (f"entries/{entry.pk}/remove", {}),
            ("close", {}), ("delete", {}),
        ):  # fmt: skip
            answer = (
                self.edit_meeting(self.m, title="x")
                if not address
                else self.post(self.m, address, **fields)
            )
            self.assertEqual(answer.status_code, 422, address)
        self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", "point-text"), ["Written"])
        for name in (
            "save",
            "save-text",
            "add-entry",
            "add-point",
            "close-minutes",
            "up",
            "save-answer",
        ):
            self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", name), [], name)

    def test_a_manager_closes_for_somebody_who_is_gone(self):
        self.text(self.m, self.p, "Written")
        self.hall.memberships.filter(user=self.user("wim")).delete()
        self.refuse(self.post(self.m, "close", self.olaf), "Only wim")
        self.done(self.m, "close", self.mara)

    def test_objections(self):
        self.refuse(self.post(self.m, "objections", self.rita, objection="No"), "aren't closed")
        self.done(self.m, "close")
        self.refuse(self.post(self.m, "objections", self.rita, objection=""), "what you object to")
        self.done(self.m, "objections", self.rita, objection="I never said that")
        self.assertEqual(
            self.post(self.m, "objections", self.mara, objection="No").status_code, 403
        )
        self.assertIn("I never said that", self.rows(self.m, testid="objection-row")[0])
        Meeting.objects.update(closed_at=timezone.now() - timedelta(days=7))
        self.done(self.m, "objections", self.olaf, objection="Late")
        Meeting.objects.update(closed_at=timezone.now() - timedelta(days=8))
        self.refuse(self.post(self.m, "objections", self.olaf, objection="Too late"), "is over")
        self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", "object", self.olaf), [])

    def test_only_who_was_there_objects(self):
        self.done(
            self.m, f"people/{self.m.participants.get(user__name='rita').pk}", **{"was-there": "1"}
        )
        self.done(self.m, "close")
        self.assertEqual(self.post(self.m, "objections", self.olaf, objection="x").status_code, 403)
        self.done(self.m, "objections", self.rita, objection="x")

    def test_opening_again(self):
        self.text(self.m, self.p, "Before")
        self.done(self.m, "close")
        self.assertEqual(self.post(self.m, "reopen", reopen_reason="x").status_code, 403)
        self.refuse(self.post(self.m, "reopen", self.mara, reopen_reason=" "), "Give the reason")
        self.done(self.m, "reopen", self.mara, reopen_reason="A wrong sum")
        self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", "change-row"), [])
        self.text(self.m, self.p, "After")
        self.text(self.m, self.p, "After")
        rows = self.rows(self.m, testid="change-row", tag="div")
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", "before"), ["Before"])
        self.assertEqual(self.on_page(f"/meeting/{self.m.pk}", "after"), ["After"])
        self.decide(self.m, self.p, "Oak")
        self.edit_meeting(self.m, place="Hut", person=self.pks("wim"))
        self.done(self.m, f"points/{self.p.root}/dealt-with", **{"dealt-with": "1"})
        whats = [one.what for one in self.m.reopenings.get().changes.all()]
        self.assertEqual(
            whats,
            [
                "Text of “Roof”",
                "New entry for “Roof”",
                "Place",
                "Who takes part",
                "“Roof”: dealt with",
            ],
        )
        self.done(self.m, "close")
        self.assertEqual(
            self.on_page(f"/meeting/{self.m.pk}", "reason", self.rita), ["A wrong sum"]
        )
        self.assertEqual(len(self.on_page(f"/meeting/{self.m.pk}", "before", self.rita)), 5)


class FilesTest(MeetingTest):
    def file(self, address, client=None):
        answer = (client or Client()).get(address)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer["Content-Type"], "text/calendar; charset=utf-8")
        text = answer.content.decode()
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split("\r\n")))
        return text.replace("\r\n ", "").split("\r\n")

    def test_calendar(self):
        (m,) = self.make(person=["rita", "olaf"], title="Roof, wall", place="Hut; yard")
        self.make(person=["olaf"], title="Not hers")
        lines = self.file(f"/meeting/{m.pk}.ics", self.wim)
        for line in ("DTSTART:20270503T090000Z", "DTEND:20270503T100000Z", "SUMMARY:Roof\\, wall",
                     "LOCATION:Hut\\; yard"):  # fmt: skip
            self.assertIn(line, lines)
        address = self.on_page("/calendar-address", "address", self.rita)[0].removeprefix(
            "http://testserver"
        )
        titles = lambda: [line for line in self.file(address) if line.startswith("SUMMARY")]  # noqa: E731
        self.assertEqual(titles(), ["SUMMARY:Roof\\, wall"])
        self.done(m, "answer", self.rita, answer="no")
        self.assertEqual(titles(), [])
        self.done(m, "answer", self.rita, answer="maybe")
        self.assertEqual(len(titles()), 1)
        Project.objects.update(public=False)
        self.hall.memberships.filter(user=self.user("rita")).delete()
        self.assertEqual(titles(), [])

    def test_pdf(self):
        (m,) = self.make(person=["wim", "rita"], guests="Böb Łuk")
        point = self.point(m, "Dächer")
        self.text(m, point, "Long text\n" * 200)
        self.decide(m, point, "Red", "")
        self.decide(m, point, "Blue", "D-1")
        self.to_do(m, point)
        for _ in range(2):
            answer = self.rita.get(f"/meeting/{m.pk}.pdf")
            self.assertEqual(answer["Content-Type"], "application/pdf")
            self.assertTrue(answer.content.startswith(b"%PDF"))
            self.done(m, "close")
            self.done(m, "objections", self.rita, objection="No")
            self.done(m, "reopen", self.mara, reopen_reason="Sum")
            self.text(m, point, "Short")
