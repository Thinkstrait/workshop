"""Who is away, and how many holidays are left"""

import re
from datetime import date
from unittest.mock import patch

from absences.models import Absence
from people.models import Team
from projects.models import Holiday

from .test_rules import RuleTest

MONDAY = date(2027, 5, 10)


class AbsencesTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.on(MONDAY)
        self.masons = Team.objects.create(name="masons", lead=self.user("rita"))
        self.masons.people.add(self.user("rita"), self.user("wim"))

    def on(self, day):
        clock = patch("django.utils.timezone.localdate", lambda *args: day)
        clock.start()
        self.addCleanup(clock.stop)

    def enter(self, client, first, last="", why="holiday", **more):
        return client.post("/absences", {"first": first, "last": last, "why": why, **more})

    def judge(self, client, what="approve", absence=None):
        absence = absence or Absence.objects.latest("pk")
        return client.post(f"/absence-requests/{absence.pk}/{what}")

    def year(self, client):
        page = client.get("/absences").content.decode()
        return [
            re.search(rf'data-testid="{name}">(.*?)<', page)[1]
            for name in ("taken", "planned", "left")
        ]

    def states(self, client):
        page = client.get("/absences").content.decode()
        return re.findall(r'data-testid="state">(.*?)<', page)

    def away(self, client, day):
        page = client.get(f"/away?day={day}").content.decode()
        rows = re.findall(r'data-testid="away-row">(.*?)</tr>', page, re.DOTALL)
        return [" ".join(re.sub(r"<[^>]*>", " ", row).split()) for row in rows]


class AbsenceTest(AbsencesTest):
    def test_only_working_days_count(self):
        self.assertEqual(self.year(self.wim), ["0", "0", "30"])
        Holiday.objects.create(day="2027-05-17", name="Whit Monday")
        self.enter(self.wim, "2027-05-13", "2027-05-18")  # Thursday, Friday, Tuesday
        self.assertEqual(self.year(self.wim), ["0", "3", "27"])
        self.enter(self.wim, "2027-05-19", "2027-05-21", half="on")
        self.assertEqual(self.year(self.wim), ["0", "4.5", "25.5"])
        self.assertEqual(self.states(self.wim), ["waiting", "waiting"])

    def test_taken_as_soon_as_the_day_has_come(self):
        self.enter(self.wim, "2027-05-13", "2027-05-18")
        self.judge(self.rita)
        self.on(date(2027, 5, 14))
        self.assertEqual(self.year(self.wim), ["2", "2", "26"])
        self.assertEqual(self.states(self.wim), ["approved"])

    def test_more_than_are_left_is_refused(self):
        address = f"/people/{self.user('wim').pk}/holidays"
        self.assertEqual(self.wim.post(address, {"holidays_per_year": "9"}).status_code, 403)
        self.assertRefused(self.admin.post(address, {"holidays_per_year": "x"}), "number", 422)
        self.admin.post(address, {"holidays_per_year": "4.5"})
        self.assertEqual(self.year(self.wim)[2], "4.5")
        self.assertRefused(self.enter(self.wim, "2027-05-17", "2027-05-21"), "only 4.5 left", 422)
        self.enter(self.wim, "2027-05-17", "2027-05-20")
        self.assertRefused(self.enter(self.wim, "2027-05-21"), "only 0.5 left", 422)
        self.enter(self.wim, "2027-05-21", half="on")
        self.assertEqual(self.year(self.wim)[2], "0")
        self.enter(self.wim, "2027-06-01", "2027-06-30", "sick")  # that isn't a holiday
        self.assertEqual(self.year(self.wim)[2], "0")

    def test_each_year_on_its_own(self):
        self.admin.post(f"/people/{self.user('wim').pk}/holidays", {"holidays_per_year": "5"})
        self.enter(self.wim, "2027-12-27", "2028-01-05")  # 5 days, and 3 in the new year
        self.assertEqual(self.year(self.wim), ["0", "5", "0"])
        self.assertContains(self.wim.get("/absences"), "In 2028: 3 planned, 2 left.")
        self.assertRefused(self.enter(self.wim, "2028-01-10", "2028-01-12"), "in 2028", 422)
        self.assertEqual(self.enter(self.wim, "2028-01-10", "2028-01-11").status_code, 302)

    def test_what_was_refused_does_not_count(self):
        self.enter(self.wim, "2027-05-17", "2027-05-21")
        self.judge(self.rita, "refuse")
        self.assertEqual(self.year(self.wim), ["0", "0", "30"])
        self.assertEqual(self.away(self.wim, "2027-05-18"), [])
        self.assertEqual(self.enter(self.wim, "2027-05-17").status_code, 302)

    def test_nobody_is_away_twice(self):
        self.enter(self.wim, "2027-05-17", "2027-05-21", "sick")
        self.assertRefused(self.enter(self.wim, "2027-05-20"), "2027-05-20", 422)
        self.enter(self.wim, "2027-05-24", half="on")
        self.assertEqual(self.enter(self.wim, "2027-05-24", "", "sick", half="on").status_code, 302)
        self.assertEqual(self.enter(self.wim, "2027-05-24", "", "sick", half="on").status_code, 422)

    def test_wrong_entries(self):
        self.assertRefused(self.enter(self.wim, "", ""), "first day", 422)
        self.assertRefused(self.enter(self.wim, "2027-05-20", "2027-05-19"), "before", 422)
        self.assertRefused(self.enter(self.wim, "2027-05-20", why="lazy"), "Why", 422)
        self.assertRefused(self.enter(self.wim, "2927-05-20"), "year", 422)

    def test_removing(self):
        self.enter(self.wim, "2027-05-20")
        absence = Absence.objects.get()
        self.assertEqual(self.rita.post(f"/absences/{absence.pk}/remove").status_code, 404)
        self.assertRedirects(self.wim.post(f"/absences/{absence.pk}/remove"), "/absences")
        self.assertEqual(self.year(self.wim), ["0", "0", "30"])


class ApprovalTest(AbsencesTest):
    def test_who_can_approve(self):
        self.enter(self.wim, "2027-05-20")
        self.assertRefused(self.guest.get("/absence-requests"), "Only the lead", 403)
        for client in (self.wim, self.guest):
            self.assertEqual(self.judge(client).status_code, 403)
        self.assertContains(self.rita.get("/absence-requests"), "2027-05-20")
        self.assertRedirects(self.judge(self.rita), "/absence-requests")
        self.assertRefused(self.judge(self.rita), "approved already", 422)

    def test_not_ones_own(self):
        self.enter(self.rita, "2027-05-20")
        self.assertContains(self.rita.get("/absences"), "2027-05-20")
        self.assertNotContains(self.rita.get("/absence-requests"), "2027-05-20")
        self.assertRefused(self.judge(self.rita), "their own", 403)
        self.assertRedirects(self.judge(self.admin), "/absence-requests")
        self.enter(self.admin, "2027-05-20")
        self.assertRefused(self.judge(self.admin), "their own", 403)
        self.assertContains(self.admin.get("/absences"), "nobody who could approve")

    def test_the_lead_of_another_team_cannot(self):
        painters = Team.objects.create(name="painters", lead=self.user("guest"))
        painters.people.add(self.user("guest"))
        self.enter(self.wim, "2027-05-20")
        self.assertEqual(self.judge(self.guest).status_code, 403)
        painters.people.add(self.user("wim"))
        self.assertEqual(self.judge(self.guest).status_code, 302)

    def test_only_what_is_left_can_be_approved(self):
        self.enter(self.wim, "2027-05-17", "2027-05-21")
        self.admin.post(f"/people/{self.user('wim').pk}/holidays", {"holidays_per_year": "3"})
        self.assertRefused(self.judge(self.rita), "only 3 left", 422)

    def test_others_do_not_learn_why(self):
        self.enter(self.wim, "2027-05-20", why="sick")
        self.assertEqual(self.states(self.wim), ["counts"])
        self.assertEqual(self.away(self.guest, "2027-05-20"), ["wim away"])
        for client in (self.wim, self.rita, self.admin):
            self.assertEqual(self.away(client, "2027-05-20"), ["wim away (sick)"])

    def test_away_only_when_it_counts(self):
        self.enter(self.wim, "2027-05-20", half="on")
        self.assertEqual(self.away(self.rita, "2027-05-20"), [])
        self.judge(self.rita)
        self.assertEqual(self.away(self.guest, "2027-05-20"), ["wim away for half the day"])
        self.assertEqual(self.guest.get("/away?day=nonsense").status_code, 422)
        self.assertEqual(self.guest.get("/away").status_code, 200)
