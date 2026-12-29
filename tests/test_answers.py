"""Answer times: working hours, the clocks, the report. Run: ./test.sh tests.test_answers"""

import random
from datetime import date, datetime, timedelta

from django.test import TestCase
from django.utils import timezone

from answers.clock import WorkingTime
from clients.models import Report
from people.models import User
from projects.models import Holiday
from tasks.models import Task

from .test_clients import ClientTest


def at(day, hour, minute=0, month=5):
    return timezone.make_aware(datetime(2027, month, day, hour, minute))


class WorkingTimeTest(TestCase):
    def test_like_counting_the_minutes(self):
        Holiday.objects.create(day="2027-05-06", name="Ascension")
        Holiday.objects.create(day="2027-05-08", name="On a Saturday")
        working, begin = WorkingTime(), at(1, 0)
        good, count = [0], 0
        for minute in range(20 * 24 * 60):
            now = timezone.localtime(begin + timedelta(minutes=minute))
            count += now.weekday() < 5 and 8 <= now.hour < 17 and now.date() != date(2027, 5, 6)
            good.append(count)
        chance = random.Random(1)
        for _ in range(500):
            a, b = sorted(chance.choices(range(20 * 24 * 60), k=2))
            found = working.between(begin + timedelta(minutes=a), begin + timedelta(minutes=b))
            self.assertEqual(found, timedelta(minutes=good[b] - good[a]), (a, b))

    @timezone.override("Europe/Berlin")
    def test_the_night_when_the_clocks_change(self):
        working = WorkingTime()
        self.assertEqual(
            working.between(at(26, 16, month=3), at(29, 9, month=3)), timedelta(hours=2)
        )
        self.assertEqual(
            working.between(at(29, 16, month=10), at(1, 9, month=11)), timedelta(hours=2)
        )


class AnswerTest(ClientTest):
    def setUp(self):
        super().setUp()
        self.set("normal", "4", "18")
        self.cleo = self.client_of()

    def set(self, priority, first, solution):
        entries = {"priority": priority, "first_answer": first, "solution": solution}
        answer = self.admin.post("/answer-times", entries)
        self.assertRedirects(answer, "/answer-times")

    def shown(self, task):
        address = f"/t/{task.pk}"
        names = ("answer-left", "solution-left", "hurry", "too-late")
        return [(self.on_page(address, name) or [None])[0] for name in names]

    def comment(self, task, text="We come", outside=True):
        self.wim.post(
            f"/t/{task.pk}/comments",
            {"comment": text} | ({"comment_for_client": "on"} if outside else {}),
        )

    def months(self, client=None):
        names = ("answered-in-time", "solved-in-time")
        return list(
            zip(
                *(self.on_page("/p/HALL/answer-report", name, client) for name in names),
                strict=True,
            )
        )

    def test_only_the_administrator(self):
        self.assertEqual(self.wim.get("/answer-times").status_code, 403)
        self.assertEqual(self.wim.post("/answer-times", {"priority": "low"}).status_code, 403)
        for change in ({"priority": "x"}, {"first_answer": "soon"}, {"solution": "-1"}):
            entries = {"priority": "low", "first_answer": "1", "solution": "2"} | change
            self.assertEqual(self.admin.post("/answer-times", entries).status_code, 422, change)
        self.assertIn("normal 4 18", self.on_page("/answer-times", "time-row", self.admin))

    def test_marks(self):
        task = self.report(self.cleo).task  # Monday, 9 o'clock
        self.assertEqual(self.shown(task), ["4.0", "18.0", None, None])
        self.now = at(3, 12)  # exactly a quarter is left
        self.assertEqual(self.shown(task), ["1.0", "15.0", None, None])
        self.now = at(3, 12, 6)
        self.assertEqual(self.shown(task), ["0.9", "14.9", "hurry: first answer", None])
        self.now = at(3, 14)
        self.assertEqual(self.shown(task), ["-1.0", "13.0", None, "too late: first answer"])
        self.comment(task, outside=False)
        self.assertEqual(self.shown(task)[0], "-1.0")
        self.comment(task)
        self.assertEqual(self.shown(task), [None, "13.0", None, None])
        self.now = at(5, 6)
        self.assertEqual(self.shown(task)[1:], ["1.0", "hurry: solution", None])
        self.now = at(5, 12)
        self.assertEqual(self.shown(task)[1:], ["-3.0", None, "too late: solution"])

    def test_waiting_stops_the_clock_for_the_solution(self):
        task = self.report(self.cleo).task
        self.now = at(3, 10)
        self.change(task, status="waiting")
        self.now = at(4, 10)
        self.assertEqual(self.shown(task)[:2], ["-6.0", "17.0"])
        self.change(task, status="in progress")
        self.now = at(4, 11)
        self.assertEqual(self.shown(task)[1], "16.0")

    def test_other_tasks_have_no_clock(self):
        task = self.new_task(for_clients="yes")
        self.assertEqual(self.shown(task), [None] * 4)

    def test_priority_without_times(self):
        task = self.report(self.cleo, urgent="low").task
        self.assertEqual(self.shown(task), [None] * 4)
        self.finish(task)
        self.assertEqual(self.months(), [("–", "–")])

    def test_changed_priority_counts(self):
        self.set("urgent", "1", "2")
        task = self.report(self.cleo).task
        self.change(task, priority="urgent")
        self.assertEqual(self.shown(task)[:2], ["1.0", "2.0"])

    def test_report_by_month(self):
        in_time, late, silent = (self.report(self.cleo, title=title).task for title in "abc")
        self.assertEqual(self.months(), [("–", "–")])
        self.comment(in_time)
        self.finish(in_time)
        self.now = at(3, 15)
        self.comment(late)
        self.assertEqual(self.months(), [("33 %", "100 %")])
        self.now = at(10, 9)
        self.finish(late)
        self.assertEqual(self.months(), [("33 %", "33 %")])
        self.now = at(1, 9, month=6)
        self.finish(self.report(self.cleo).task)
        page = self.wim.get("/p/HALL/answer-report").content.decode()
        self.assertLess(page.index('data-month="2027-06"'), page.index('data-month="2027-05"'))
        self.assertEqual(self.months(), [("100 %", "100 %"), ("33 %", "33 %")])
        self.set("normal", "0.5", "0.5")  # what is certain stays
        self.assertEqual(self.months(), [("100 %", "100 %"), ("33 %", "33 %")])
        self.assertTrue(Task.objects.get(pk=silent.pk).status.closed is False)

    def test_opened_again_goes_on(self):
        task = self.report(self.cleo).task
        self.now = at(3, 10)
        self.finish(task)
        self.now = at(4, 10)
        self.cleo.post(f"/client/HALL/tasks/{task.pk}/not-accept", {"what_is_wrong": "Still wet"})
        self.assertEqual(self.shown(task)[:2], [None, "17.0"])
        self.assertIsNone(Report.objects.get().solved_at)

    def test_people_without_an_account(self):
        self.fill_in(self.form_link(), urgent="normal")
        self.assertEqual(self.shown(Task.objects.get()), ["4.0", "18.0", None, None])
        self.assertTrue(User.objects.filter(kind="guest").exists())
