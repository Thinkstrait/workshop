"""Things that are reserved for tasks"""

import re
from datetime import date
from unittest.mock import patch

from projects.models import Project
from things.models import Reservation, Thing

from .test_rules import RuleTest


class ThingsTest(RuleTest):
    def setUp(self):
        super().setUp()
        Project.objects.update(works_on="12345")
        clock = patch("django.utils.timezone.localdate", lambda *args: date(2027, 5, 3))
        clock.start()
        self.addCleanup(clock.stop)
        self.admin.post("/things", {"name": "crane", "how_many": "1"})
        self.admin.post("/things", {"name": "van", "how_many": "2"})
        self.task = self.new_task(title="Beam", start="2027-05-10", due="2027-05-12")
        self.other = self.new_task(title="Wall", start="2027-05-17", due="2027-05-19")

    def reserve(self, task, first, last="", thing="crane", client=None):
        thing = Thing.objects.get(name=thing).pk
        entries = {"thing": thing, "from": first, "to": last}
        return (client or self.wim).post(f"/t/{task.pk}/reservations", entries)

    def move(self, task, start, due):
        task.refresh_from_db()
        answer = self.save(self.wim, task, start=start, due=due)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return self.wim.get(answer.url).content.decode()

    def days(self, task):
        return [
            (str(one.first)[5:], str(one.last)[5:], one.to_check)
            for one in task.reservations.order_by("first")
        ]

    def calendar(self, client, month="2027-05"):
        """{day: [what is reserved]}, without empty days"""
        page = client.get(f"/things-calendar?month={month}").content.decode()
        parts = re.split(r'data-testid="day" data-day="(.*?)"', page)[1:]
        found = {}
        for day, part in zip(parts[::2], parts[1::2]):
            entries = re.findall(r'data-testid="reservation"[^>]*>(.*?)</(?:a|span)>', part)
            if entries:
                found[day] = [re.sub(r"<.*?>", "", entry) for entry in entries]
        return found


class ThingTest(ThingsTest):
    def test_only_the_administrator(self):
        self.assertRefused(self.wim.get("/things"), "administrator", 403)
        answer = self.admin.post("/things", {"name": "x", "how_many": "-1"})
        self.assertRefused(answer, "whole number", 422)

    def test_how_many_there_are(self):
        self.reserve(self.task, "2027-05-10", "2027-05-12", "van")
        self.reserve(self.other, "2027-05-12", "2027-05-13", "van")
        answer = self.admin.post("/things", {"name": "Van", "how_many": "1"})
        self.assertRefused(answer, "On 2027-05-12 there are 2", 422)
        self.admin.post("/things", {"name": "van", "how_many": "3"})
        self.assertEqual(Thing.objects.get(name="van").how_many, 3)


class ReservationTest(ThingsTest):
    def test_nobody_reserves_the_same_day_twice(self):
        self.assertEqual(self.reserve(self.task, "2027-05-10", "2027-05-12").status_code, 302)
        for first, last in (("05-12", "05-14"), ("05-08", "05-10"), ("05-01", "05-31")):
            answer = self.reserve(self.other, f"2027-{first}", f"2027-{last}")
            self.assertRefused(answer, "reserved already on", 422)
        self.assertEqual(self.reserve(self.other, "2027-05-13").status_code, 302)
        self.assertEqual(self.days(self.other), [("05-13", "05-13", False)])

    def test_of_two_vans_there_are_two(self):
        self.reserve(self.task, "2027-05-10", "2027-05-12", "van")
        self.reserve(self.task, "2027-05-14", "2027-05-18", "van")
        # On no day more than two, although three reservations lie in these days
        answer = self.reserve(self.other, "2027-05-10", "2027-05-18", "van")
        self.assertEqual(answer.status_code, 302, self.error(answer))
        answer = self.reserve(self.other, "2027-05-13", "2027-05-14", "van")
        self.assertRefused(answer, "All 2 of “van” are reserved already on 2027-05-14", 422)

    def test_wrong_entries_and_rights(self):
        self.assertRefused(self.reserve(self.task, "2027-05-12", "2027-05-10"), "before", 422)
        self.assertRefused(self.reserve(self.task, ""), "first day", 422)
        answer = self.reserve(self.task, "2027-05-12", client=self.rita)
        self.assertEqual(answer.status_code, 403)
        self.reserve(self.task, "2027-05-12")
        one = Reservation.objects.get()
        self.assertEqual(
            self.rita.post(f"/t/{self.task.pk}/reservations/{one.pk}/remove").status_code, 403
        )
        self.assertEqual(
            self.wim.post(f"/t/{self.other.pk}/reservations/{one.pk}/remove").status_code, 404
        )
        self.wim.post(f"/t/{self.task.pk}/reservations/{one.pk}/remove")
        self.assertFalse(Reservation.objects.exists())

    def test_calendar(self):
        beam = self.new_task("ROOF", title="Secret beam")
        self.reserve(beam, "2027-05-10", "2027-05-11", "van")
        self.reserve(self.task, "2027-05-11")
        self.assertEqual(
            self.calendar(self.wim),
            {"2027-05-10": ["van: Secret beam"], "2027-05-11": ["crane: Beam", "van: Secret beam"]},
        )
        self.assertEqual(self.calendar(self.guest)["2027-05-10"], ["van: other work"])
        self.assertNotContains(self.guest.get("/things-calendar?month=2027-05"), "Secret")
        self.assertEqual(self.calendar(self.wim, "2027-06"), {})


class MovingTest(ThingsTest):
    def test_the_reservation_moves_along(self):
        self.reserve(self.task, "2027-05-11", "2027-05-12")
        page = self.move(self.task, "2027-05-17", "2027-05-19")
        self.assertEqual(self.days(self.task), [("05-18", "05-19", False)])
        self.assertIn("moved along, to 2027-05-18 to 2027-05-19", page)
        self.assertNotIn('data-testid="to-check"', page)

    def test_not_free_then(self):
        self.reserve(self.task, "2027-05-10", "2027-05-12")
        self.reserve(self.other, "2027-05-19")
        page = self.move(self.task, "2027-05-17", "2027-05-19")
        self.task.refresh_from_db()
        self.assertEqual(str(self.task.start), "2027-05-17")  # the task moves all the same
        self.assertEqual(self.days(self.task), [("05-10", "05-12", True)])
        self.assertIn('data-testid="to-check"', page)
        self.assertIn('data-testid="warning"', page)
        self.assertContains(self.wim.get("/things-calendar?month=2027-05"), "To be checked")
        page = self.move(self.task, "2027-05-24", "2027-05-26")  # free here, so all is well
        self.assertEqual(self.days(self.task), [("05-24", "05-26", False)])

    def test_keeping_the_days(self):
        self.reserve(self.task, "2027-05-10")
        self.reserve(self.other, "2027-05-17")
        self.move(self.task, "2027-05-17", "2027-05-19")
        one = self.task.reservations.get()
        self.wim.post(f"/t/{self.task.pk}/reservations/{one.pk}/keep")
        self.assertEqual(self.days(self.task), [("05-10", "05-10", False)])

    def test_two_that_change_places(self):
        """What moves away in the same step isn't in the way."""
        parent = self.new_task(title="Hall")
        for task in (self.task, self.other):
            task.refresh_from_db()
            self.save(self.wim, task, parent=parent.pk, start=task.start, due=task.due)
        self.reserve(self.task, "2027-05-10", "2027-05-12")
        self.reserve(self.other, "2027-05-17", "2027-05-19")
        parent.refresh_from_db()
        entries = {"number": parent.pk, "by": "7", "version": parent.version}
        self.wim.post("/p/HALL/timeline/move", entries)
        self.assertEqual(self.days(self.task), [("05-17", "05-19", False)])
        self.assertEqual(self.days(self.other), [("05-24", "05-26", False)])

    def test_what_follows_takes_its_things_along(self):
        self.wim.post(
            f"/t/{self.task.pk}/relations", {"relation": "followed by", "other": self.other.pk}
        )
        self.reserve(self.other, "2027-05-17", "2027-05-19")
        self.move(self.task, "2027-05-10", "2027-05-18")
        self.assertEqual(self.days(self.other), [("05-19", "05-21", False)])

        third = self.new_task(title="Third", start="2027-05-24", due="2027-05-24")
        self.reserve(third, "2027-05-24")
        page = self.move(self.task, "2027-05-10", "2027-05-21")
        self.assertEqual(self.days(self.other), [("05-19", "05-21", True)])
        self.assertIn("has to be checked", page)

    def test_only_longer(self):
        self.reserve(self.task, "2027-05-10")
        self.reserve(self.task, "2027-05-12", thing="van")
        self.move(self.task, "2027-05-10", "2027-05-14")
        self.assertEqual(self.days(self.task)[0], ("05-10", "05-10", False))
