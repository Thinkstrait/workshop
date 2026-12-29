"""Rates, other costs, budget, forecast, invoices. Run: ./test.sh tests.test_money"""

import io
import re
from datetime import UTC, date, datetime
from html import unescape

from django.test import SimpleTestCase

from hours.models import Entry
from money.models import BilledHours, BudgetLine, Cost, Invoice, Rate
from money.pdf import pdf_of
from projects.models import Project
from tasks.models import Task
from workshop.amounts import divide, show_money
from workshop.forms import MoneyField

from .test_hours import HoursTest


class CentsTest(SimpleTestCase):
    def test_rounding_and_showing(self):
        self.assertEqual([divide(n, 10) for n in (4, 5, 14, 15, 25, 0)], [0, 1, 1, 2, 3, 0])
        self.assertEqual(
            [show_money(n) for n in (0, 5, 123450, -5, -119000)],
            ["0.00", "0.05", "1234.50", "-0.05", "-1190.00"],
        )

    def test_reading(self):
        field = MoneyField(label="Price", missing="missing")
        for text, cents in (
            ("1234.50", 123450),
            ("1234,5", 123450),
            ("0", 0),
            (" 7 ", 700),
            (".5", 50),
            ("0.29", 29),
        ):
            self.assertEqual(field.clean(text), cents, text)
        for text in (
            "",
            "x",
            "-1",
            "1.234",
            "1.234,50",
            "1,234.50",
            "1e3",
            "٣",
            ".",
            "999999999",
            "NaN",
        ):
            with self.assertRaises(Exception, msg=text) as caught:
                field.clean(text)
            self.assertEqual(type(caught.exception).__name__, "ValidationError", text)


class MoneyTest(HoursTest):
    """guest manages the town hall, rita the roof inside it, wim works in both."""

    def later(self, *day):
        """It is another day now, and nobody's session has ended."""
        self.now = datetime(*day, 12, tzinfo=UTC)
        for name in ("admin", "wim", "rita", "guest"):
            getattr(self, name).force_login(self.user(name))

    def rate(self, name, rate, day="2027-01-01", project="", client=None):
        entries = {
            "person": self.user(name).pk,
            "rate": rate,
            "valid_from": day,
            "project": project,
        }
        return (client or self.admin).post("/rates", entries)

    def cost(self, text="Oak", amount="12.5", price="4.10", project="HALL", client=None, **fields):
        entries = {
            "day": "2027-05-10",
            "text": text,
            "cost_kind": "material",
            "amount": amount,
            "unit": "m²",
            "price": price,
            "task_number": "",
        }
        answer = (client or self.admin).post(f"/p/{project}/costs", entries | fields)
        return answer

    def line(self, amount, kind="work", project="HALL"):
        entries = {"name": "Craft", "budget_kind": kind, "amount": amount}
        answer = self.admin.post(f"/p/{project}/budget", entries)
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def settings(self, client=None, project="HALL", **fields):
        found = Project.objects.get(key=project)
        entries = {"name": found.name, "version": found.version, "public": "on"}
        return (client or self.admin).post(f"/p/{project}/settings", entries | fields)

    def kinds(self, inside=False, client=None):
        """{kind: [budget, used, left, percent, mark]}"""
        answer = (client or self.guest).get("/p/HALL/budget" + ("?with_inside=1" if inside else ""))
        page = re.sub(r"<template.*?</template>", "", answer.content.decode(), flags=re.DOTALL)
        self.forecast = re.search(r'data-testid="forecast">([^<]*)<', page)[1]
        found = {}
        for kind, row in re.findall(r'data-kind="([^"]*)"[^>]*>(.*?)</tr>', page, re.DOTALL):
            found[kind] = re.findall(r'data-testid="(?:budget|used|left|percent)">([^<]*)<', row)
            found[kind] += re.findall(r'data-testid="(warning|over)"', row)
        return found

    def propose(self, project="HALL", first="2027-01-01", last="2027-05-14", client=None):
        """The entries of the form for issuing"""
        answer = (client or self.admin).get(f"/p/{project}/new-invoice?from={first}&to={last}")
        self.assertEqual(answer.status_code, 200, self.error(answer))
        return self.sent(answer)

    def sent(self, answer):
        page = answer.content.decode()
        names = ("from", "to", "fingerprint", "shown")
        entries = {
            n: re.search(rf'type="hidden" name="{n}" value="([^"]*)"', page)[1] for n in names
        }
        self.proposed = [
            [
                unescape(text)
                for text in re.search(
                    r"<label[^>]*>(.*?)</label>.*data-testid=\"sum\">([^<]*)<", row, re.DOTALL
                ).groups()
            ]
            for row in re.findall(r'data-testid="line-row"(.*?)</tr>', page, re.DOTALL)
        ]
        self.sums = [
            re.search(rf'data-testid="{n}">([^<]*)<', page)[1] for n in ("net", "tax-sum", "total")
        ]
        return entries | {"use": re.findall(r'name="use" value="([^"]*)"[^>]* checked', page)}

    def issue(self, project="HALL", client=None, entries=None):
        client = client or self.admin
        answer = client.post(
            f"/p/{project}/new-invoice", entries or self.propose(project, client=client)
        )
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Invoice.objects.latest("pk")

    def cancel(self, invoice, client=None):
        return (client or self.admin).post(f"/i/{invoice}/cancel")

    def money(self, client=None):
        page = (client or self.admin).get("/money").content.decode()
        rows = {}
        for row in re.findall(r'data-testid="project-row"(.*?)</tr>', page, re.DOTALL):
            rows[re.search(r'class="key">(\w+)', row)[1]] = re.findall(
                r'data-testid="\w+">([^<]*)<', row
            )
        rows["all"] = re.findall(r'data-testid="all-\w+">([^<]*)<', page)
        return rows


class RateTest(MoneyTest):
    def costs(self, task, client=None):
        return self.texts(client or self.admin, f"/t/{task.pk}", "cost")

    def test_which_rate_counts(self):
        hall, roof = self.new_task(), self.new_task("ROOF")
        for task in (hall, roof):
            for day in ("2027-03-31", "2027-04-01", "2027-05-01"):
                self.entered(task, "1", day)
        self.assertEqual(self.costs(hall), ["0.00"] * 3)
        self.assertContains(self.guest.get(f"/t/{hall.pk}"), "no rate")
        self.rate("wim", "50", "2027-04-01")
        self.rate("wim", "60", "2027-05-01")
        self.rate("wim", "99.99", "2027-04-15", "HALL")
        self.assertEqual(self.costs(hall), ["99.99", "50.00", "0.00"])  # the latest first
        self.assertEqual(self.costs(roof), ["60.00", "50.00", "0.00"])
        self.rate("wim", "55", "2027-04-01")  # corrected
        self.assertEqual(Rate.objects.count(), 3)
        self.assertEqual(self.costs(roof), ["60.00", "55.00", "0.00"])
        self.admin.post(f"/rates/{Rate.objects.get(cents=6000).pk}/remove")
        self.assertEqual(self.costs(roof), ["55.00", "55.00", "0.00"])

    def test_rounded_for_each_entry(self):
        task = self.new_task()
        self.rate("wim", "0.30")
        for _ in range(3):
            self.entered(task, "0:01")  # half a cent
        self.assertEqual(self.costs(task), ["0.01"] * 3)
        self.assertEqual(self.kinds()["work"][1], "0.03")

    def test_what_is_refused(self):
        for client in (self.guest, self.wim):
            self.assertRefused(client.get("/rates"), "administrator", 403)
            self.assertRefused(self.rate("wim", "50", client=client), "administrator", 403)
        for rate, day, project, reason in (
            ("", "2027-01-01", "", "Enter the rate"),
            ("1.234", "2027-01-01", "", "2 digits"),
            ("-1", "2027-01-01", "", "less than 0"),
            ("50", "", "", "Enter the day"),
            ("50", "0207-01-01", "", "right?"),
            ("50", "2027-01-01", "NONE", "from the list"),
        ):
            self.assertRefused(self.rate("wim", rate, day, project), reason, 422)
        answer = self.admin.post("/rates", {"person": "", "rate": "1", "valid_from": "2027-01-01"})
        self.assertRefused(answer, "Choose the person", 422)
        self.assertFalse(Rate.objects.exists())


class SecretTest(MoneyTest):
    def test_only_managers_see_money(self):
        task, roof = (
            self.new_task(assignee=self.user("wim").pk, estimate="8"),
            self.new_task("ROOF"),
        )
        self.rate("wim", "77.77")
        self.entered(task, "1")
        self.entered(roof, "1")
        self.cost(price="7.70", task_number=task.pk)
        self.line("777.70")
        self.settings(surcharge="7.77")
        invoice = self.issue()
        self.cost(price="7.70")
        cost = Cost.objects.latest("pk")
        pages = [
            "/costs",
            f"/costs/{cost.pk}",
            "/budget",
            "/new-invoice",
            "/new-invoice?from=2027-01-01&to=2027-05-14",
            "/settings",
        ]
        for client in (self.wim, self.rita):
            for page in pages:
                self.assertRefused(client.get(f"/p/HALL{page}"), "manager", 403)
            for page in (f"/i/{invoice}", f"/i/{invoice}.pdf"):
                self.assertRefused(client.get(page), "manager", 403)
            for page in (
                f"/p/HALL/costs/{cost.pk}/delete",
                f"/i/{invoice}/cancel",
                f"/i/{invoice}/paid",
                f"/p/HALL/budget/{BudgetLine.objects.get().pk}/remove",
                "/p/HALL/new-invoice",
                "/p/HALL/costs",
                "/p/HALL/budget",
            ):
                self.assertEqual(
                    client.post(page, {"paid_on": "2027-05-14"}).status_code, 403, page
                )
        for page in ("/money", "/invoices"):
            self.assertRefused(self.wim.get(page), "managers", 403)
        for page in (
            f"/t/{task.pk}",
            f"/t/{task.pk}/hours/{Entry.objects.get(task=roof).pk}",
            f"/t/{roof.pk}",
            "/week",
            "/months",
            "/hours",
            "/hours.csv",
            "/tasks",
            "/tasks.csv",
            "/p/HALL",
            "/p/HALL/tasks",
            "/p/HALL/roadmap",
            "/projects",
            "/my-tasks",
            "/search?search=Oak",
        ):
            text = self.wim.get(page).content.decode()
            for secret in (
                "77.77",
                "7.7",
                'data-testid="cost"',
                "/money",
                "/costs",
                "/budget",
                "/invoices",
                "no rate",
            ):
                self.assertNotIn(secret, text, page)
        # A manager of one project sees nothing of the others.
        self.assertEqual(
            self.rita.get(f"/t/{roof.pk}").content.decode().count('data-testid="cost"'), 1
        )
        self.assertEqual(
            self.rita.get(f"/t/{task.pk}").content.decode().count('data-testid="cost"'), 0
        )
        self.assertEqual(set(self.money(self.rita)), {"ROOF", "all"})
        self.assertEqual(self.count(self.rita, "/invoices", "invoice-row"), 0)
        self.assertEqual(self.count(self.guest, "/invoices", "invoice-row"), 1)
        self.issue("ROOF")
        self.assertEqual(self.guest.get("/i/2027-0002").status_code, 404)  # hidden from them
        self.assertEqual(self.guest.get("/i/2027-0009").status_code, 404)
        self.assertEqual(self.rita.get("/i/2027-0002").status_code, 200)

    def test_inside_only_with_what_one_manages(self):
        roof = self.new_task("ROOF")
        self.rate("wim", "10")
        self.entered(roof, "1")
        page = self.guest.get("/p/HALL/budget?with_inside=1").content.decode()
        self.assertNotIn("10.00", page)
        self.assertNotIn("with-inside", page)
        self.assertNotIn("Roof", page)
        self.assertIn("1 project inside isn&#x27;t counted", page)


class CostTest(MoneyTest):
    def test_sums(self):
        for amount, price, expected in (
            ("12.5", "4.10", "51.25"),
            ("0.5", "0.01", "0.01"),
            ("1.5", "0.33", "0.50"),
            ("0.333", "10", "3.33"),
            ("2", "1234,50", "2469.00"),
            ("999999.999", "99999999.99", "99999999890000.00"),
        ):
            self.assertRedirects(self.cost(amount=amount, price=price), "/p/HALL/costs")
            self.assertEqual(self.texts(self.guest, "/p/HALL/costs", "sum")[0], expected)
        self.assertContains(self.guest.get("/p/HALL/costs"), "12.5 m²")

    def test_change_and_delete(self):
        task, other = self.new_task(), self.new_task("ROOF")
        self.assertRefused(self.cost(task_number=other.pk), f"no task {other.pk}", 422)
        self.cost(task_number=f"#{task.pk}")
        cost = Cost.objects.get()
        self.assertEqual(cost.task, task)
        self.assertRefused(self.admin.post(f"/t/{task.pk}/delete"), "costs", 422)
        address = f"/p/HALL/costs/{cost.pk}"
        self.assertContains(self.guest.get(address), 'value="4.10"')
        entries = {
            "day": "2027-05-11",
            "text": "Pine",
            "cost_kind": "machines",
            "amount": "2",
            "unit": "",
            "price": "3",
            "task_number": "",
            "version": 1,
        }
        self.assertRedirects(self.guest.post(address, entries), "/p/HALL/costs")
        self.assertRefused(self.guest.post(address, entries), "somebody has changed", 409)
        cost.refresh_from_db()
        self.assertEqual(
            (cost.text, cost.kind, cost.sum, cost.task), ("Pine", "machines", "6.00", None)
        )
        self.assertEqual(self.rita.post(f"/p/ROOF/costs/{cost.pk}/delete").status_code, 404)
        self.guest.post(f"{address}/delete")
        self.assertFalse(Cost.objects.exists())
        self.assertEqual(self.admin.post(f"/t/{task.pk}/delete").status_code, 302)

    def test_what_is_refused(self):
        for fields, reason in (
            ({"text": ""}, "what the cost is for"),
            ({"cost_kind": "work"}, "Kind"),
            ({"amount": "0"}, "more than 0"),
            ({"amount": "-1"}, "less than 0"),
            ({"price": "x"}, "1234.50"),
            ({"day": "10.5.2027"}, "2027-05-14"),
            ({"task_number": "x"}, "number of a task"),
        ):
            self.assertRefused(self.cost(**fields), reason, 422)


class BudgetTest(MoneyTest):
    def test_without_anything(self):
        nothing = ["0.00", "0.00", "0.00", "0 %"]
        self.assertEqual(
            self.kinds(),
            dict.fromkeys(["work", "material", "machines", "outside firms", "all"], nothing),
        )
        self.cost("Oak", "1", "5")
        self.assertEqual(self.kinds()["all"], ["0.00", "5.00", "-5.00", "–"])

    def test_marks(self):
        self.line("60", "material")
        self.line("40", "material")
        self.line("100", "machines")
        self.cost(amount="1", price="79.99")
        self.assertEqual(self.kinds()["material"], ["100.00", "79.99", "20.01", "79 %"])
        self.cost(amount="1", price="0.01")
        self.assertEqual(self.kinds()["material"], ["100.00", "80.00", "20.00", "80 %", "warning"])
        self.cost(amount="1", price="19.99")
        self.assertEqual(self.kinds()["material"], ["100.00", "99.99", "0.01", "99 %", "warning"])
        self.cost(amount="1", price="0.01")
        self.assertEqual(self.kinds()["material"], ["100.00", "100.00", "0.00", "100 %", "over"])
        self.assertEqual(self.kinds()["all"], ["200.00", "100.00", "100.00", "50 %"])
        self.cost(amount="1", price="1", cost_kind="outside firms")
        self.assertEqual(self.kinds()["outside firms"], ["0.00", "1.00", "-1.00", "–", "over"])
        self.admin.post(f"/p/HALL/budget/{BudgetLine.objects.first().pk}/remove")
        self.assertEqual(self.kinds()["material"][0], "40.00")
        self.assertEqual(self.count(self.guest, "/p/HALL/budget", "budget-row"), 2)

    def test_with_the_projects_inside(self):
        deep = Project.objects.create(key="DEEP", name="Deep", parent=self.roof, works_on="1234567")
        self.join(self.roof, "guest", "manager")
        for project, amount in (("HALL", "1"), ("ROOF", "10"), ("DEEP", "100")):
            self.cost(amount=amount, price="1", project=project)
            self.line("1000", "material", project)
        self.join(deep, "wim", "worker")
        self.assertEqual(self.kinds()["all"][:2], ["1000.00", "1.00"])
        self.assertEqual(self.kinds(True, self.admin)["all"][:2], ["3000.00", "111.00"])
        self.assertEqual(self.forecast, "111.00")
        self.assertEqual(self.kinds(True)["all"][:2], ["2000.00", "11.00"])  # not DEEP
        page = self.admin.get("/p/HALL/budget").content.decode()  # the other one is ready there
        self.assertIn("111.00", page[page.index("<template") : page.index("</template>")])
        self.assertEqual(self.count(self.admin, "/p/DEEP/budget", "with-inside"), 0)

    def forecast_is(self, expected):
        self.kinds()
        self.assertEqual(self.forecast, expected)

    def test_forecast(self):
        wim, rita = self.user("wim").pk, self.user("rita").pk
        self.rate("wim", "60", "2027-05-01")
        self.rate("wim", "30", "2027-04-01")
        self.rate("wim", "600", "2027-05-15")  # tomorrow
        self.join(self.hall, "rita", "worker")
        self.rate("rita", "20.01")
        self.rate("admin", "1000")  # not in the team
        task = self.new_task(estimate="10", assignee=wim)
        self.forecast_is("600.00")
        self.entered(task, "4", "2027-04-30")
        self.forecast_is("480.00")  # 4 * 30 + 6 * 60
        self.entered(task, "7", "2027-05-01")
        self.forecast_is("540.00")  # 4 * 30 + 7 * 60, and nothing is left
        nobody = self.new_task(estimate="0.5")
        self.forecast_is("560.00")  # 0.5 * 40.005 = 20.0025
        self.save(self.wim, Task.objects.get(pk=nobody.pk), assignee=rita, estimate="0.5")
        self.forecast_is("550.01")  # 10.005
        self.save(self.wim, Task.objects.get(pk=nobody.pk), status="cancelled", estimate="100")
        self.forecast_is("540.00")
        self.cost(amount="1", price="7")
        self.forecast_is("547.00")

    def test_forecast_of_parents(self):
        self.rate("wim", "10")
        wim = self.user("wim").pk
        top = self.new_task(estimate="100", assignee=wim)
        self.entered(top, "1")
        sub = self.new_task(parent=top.pk, estimate="3", assignee=wim)
        self.new_task(parent=sub.pk, estimate="5", assignee=wim)
        self.new_task(parent=top.pk, assignee=wim)
        self.forecast_is("60.00")  # one hour at the top, and five below

    def test_no_rate(self):
        self.new_task(estimate="5")
        self.forecast_is("0.00")
        self.new_task(estimate="5", assignee=self.user("wim").pk)
        self.assertContains(self.guest.get("/p/HALL/budget"), "some hours of wim")


class InvoiceTest(MoneyTest):
    def setUp(self):
        super().setUp()
        self.rate("wim", "50")
        self.rate("rita", "33.33")
        self.join(self.hall, "rita", "worker")
        self.task, self.other = self.new_task(), self.new_task()
        self.first = self.entered(self.task, "1:30", "2027-05-01")
        self.entered(self.other, "2", "2027-05-02")
        self.entered(self.other, "1", "2027-05-03", work_kind=self.planning.pk)
        self.entered(self.task, "1", "2027-05-03", client=self.rita)
        self.cost()  # 51.25 on 2027-05-10

    def test_proposal(self):
        self.propose()
        lines = [
            ["rita, craft: 1:00 hours", "33.33"],
            ["wim, planning: 1:00 hours", "50.00"],
            ["wim, craft: 3:30 hours", "175.00"],
            ["2027-05-10 Oak, 12.5 m²", "51.25"],
        ]
        self.assertEqual(self.proposed, lines)
        self.assertEqual(self.sums, ["309.58", "58.82", "368.40"])
        answer = self.settings(
            surcharge="10", tax="7,5", client_address="Town of X\r\nMain street 1"
        )
        self.assertRedirects(answer, "/p/HALL")
        self.propose(first="2027-05-02", last="2027-05-10")
        self.assertEqual([s for _, s in self.proposed], ["36.66", "55.00", "110.00", "56.38"])
        self.assertEqual(self.sums, ["258.04", "19.35", "277.39"])
        self.settings(tax="0")
        self.propose()
        self.assertEqual(self.sums[1], "0.00")
        page = self.admin.get("/p/HALL/new-invoice?from=2027-01-01&to=2027-01-31")
        self.assertContains(page, "Nothing in this period")
        for period, reason in (
            ("from=&to=", "first day"),
            ("from=2027-05-02&to=2027-05-01", "ends before"),
        ):
            self.assertRefused(self.guest.get(f"/p/HALL/new-invoice?{period}"), reason, 422)

    def test_settings(self):
        self.settings(surcharge="10", tax="0", client_address="X")
        self.settings()  # a form without them, as before
        project = Project.objects.get(key="HALL")
        self.assertEqual((project.surcharge, project.tax, project.client_address), (10, 0, "X"))
        self.assertContains(self.guest.get("/p/HALL/settings"), 'value="10"')
        self.assertRefused(self.settings(tax=""), "0 if there is none", 422)
        self.assertRefused(self.settings(tax="x"), "number like", 422)
        self.settings(surcharge="")
        self.assertEqual(Project.objects.get(key="HALL").surcharge, 0)

    def test_leaving_out_lines(self):
        entries = self.propose()
        self.assertRefused(
            self.admin.post("/p/HALL/new-invoice", entries | {"use": []}), "at least one", 422
        )
        entries["use"] = [entries["use"][0], entries["use"][3]]
        invoice = self.issue(entries=entries)
        self.assertEqual(
            [line.text for line in invoice.lines.all()],
            ["rita, craft: 1:00 hours", "2027-05-10 Oak, 12.5 m²"],
        )
        self.assertEqual(
            (invoice.net, invoice.tax_sum, invoice.total), ("84.58", "16.07", "100.65")
        )
        self.propose()
        self.assertEqual(
            [text for text, _ in self.proposed],
            ["wim, planning: 1:00 hours", "wim, craft: 3:30 hours"],
        )

    def test_only_what_was_seen_is_issued(self):
        entries = self.propose()
        entries["use"] = entries["use"][1:]
        self.rate("wim", "60")
        self.cost("Nails")
        answer = self.admin.post("/p/HALL/new-invoice", entries)
        self.assertRefused(answer, "have changed", 409)
        self.assertFalse(Invoice.objects.exists())
        again = self.sent(answer)
        self.assertEqual(again["use"], [*entries["use"], f"c-{Cost.objects.latest('pk').pk}"])
        self.assertEqual(self.issue(entries=again).lines.count(), 4)

    def test_fixed(self):
        self.settings(client_address="Town of X")
        invoice = self.issue()
        self.assertEqual(invoice.number, "2027-0001")
        page = self.guest.get("/i/2027-0001").content.decode()
        self.rate("wim", "500")
        self.rate("wim", "500", project="HALL")
        self.settings(client_address="Y", tax="0", name="Other name")
        project = Project.objects.get(key="HALL")
        project.name = "Town hall"  # only the link above the page follows it
        project.save()
        again = self.guest.get("/i/2027-0001").content.decode()
        token = r'name="csrfmiddlewaretoken" value="\w+"'
        self.assertEqual(re.sub(token, "", again), re.sub(token, "", page))
        self.assertEqual(self.texts(self.guest, f"/t/{self.task.pk}", "cost"), ["33.33", "75.00"])
        self.assertEqual(self.kinds()["all"][1], "309.58")
        for client in (self.wim, self.guest, self.admin):
            person = {"for_person": self.user("wim").pk} if client != self.wim else {}
            self.assertRefused(
                self.edit(self.first, client, time="2", **person), "on an invoice", 422
            )
            self.assertRefused(self.remove(self.first, client), "on an invoice", 422)
            self.assertRefused(
                client.get(f"/t/{self.task.pk}/hours/{self.first.pk}"), "on an invoice", 403
            )
            self.assertEqual(self.count(client, f"/t/{self.task.pk}", "delete-time"), 0)
        cells = {"day": "2027-05-03", "do": "save", f"cell-{self.other.pk}-2027-05-03": "2"}
        for text in ("2", ""):
            answer = self.wim.post("/week", cells | {f"cell-{self.other.pk}-2027-05-03": text})
            self.assertRefused(answer, "on an invoice", 422)
        cost = Cost.objects.get()
        for way in ("", "/delete"):
            answer = self.guest.post(f"/p/HALL/costs/{cost.pk}{way}", {"text": "x"})
            self.assertRefused(answer, "2027-0001", 422)
        self.assertEqual(self.count(self.guest, "/p/HALL/costs", "delete"), 0)
        self.assertEqual(self.texts(self.guest, "/p/HALL/costs", "sum"), ["51.25"])
        self.entered(self.task, "1")  # new hours go on

    def test_cancel(self):
        invoice = self.issue()
        self.rate("wim", "100")
        self.assertRedirects(self.cancel(invoice, self.guest), "/i/2027-0002")
        texts = lambda name: self.texts(self.guest, "/i/2027-0002", name)
        self.assertEqual(texts("sum"), ["-33.33", "-50.00", "-175.00", "-51.25"])
        self.assertEqual(
            [texts(n)[0] for n in ("net", "tax-sum", "total")], ["-309.58", "-58.82", "-368.40"]
        )
        self.assertEqual(self.texts(self.guest, "/i/2027-0001", "total"), ["368.40"])
        self.assertRefused(self.cancel("2027-0001"), "cancelled already, by 2027-0002", 422)
        self.assertRefused(self.cancel("2027-0002"), "a cancellation itself", 422)
        for number in ("2027-0001", "2027-0002"):
            self.assertRefused(
                self.admin.post(f"/i/{number}/paid", {"paid_on": "2027-05-14"}),
                "cancelled invoice",
                422,
            )
            self.assertEqual(self.count(self.admin, f"/i/{number}", "cancel-invoice"), 0)
        self.assertFalse(BilledHours.objects.exists())
        self.assertEqual(self.edit(self.first, time="2").status_code, 302)
        self.issue()
        self.assertEqual(
            [i.number for i in Invoice.objects.all()], ["2027-0003", "2027-0002", "2027-0001"]
        )
        self.assertEqual(self.texts(self.guest, "/i/2027-0003", "sum")[2], "400.00")
        self.assertEqual(
            self.texts(self.guest, "/invoices", "state"), ["open", "cancelled", "cancelled"]
        )
        self.assertEqual(self.texts(self.guest, "/invoices", "total")[1], "-368.40")
        self.assertEqual(self.count(self.guest, "/invoices?state=open", "invoice-row"), 1)

    def test_numbers_in_a_new_year(self):
        self.issue()
        self.later(2027, 12, 31)
        self.cost()
        self.issue()
        self.later(2028, 1, 1)
        self.cancel("2027-0002")
        self.assertEqual(
            [i.number for i in Invoice.objects.all()], ["2028-0001", "2027-0002", "2027-0001"]
        )
        for wrong in (
            "2027-1",
            "2027-00001",
            "x",
            "2027-٣",
            "2027",
            "9" * 30 + "-1",
            "-",
            "2027-0003",
        ):
            self.assertEqual(self.admin.get(f"/i/{wrong}").status_code, 404, wrong)

    def test_paying(self):
        self.issue()
        state = lambda: self.texts(self.guest, "/invoices", "state")
        pay = lambda day: self.guest.post("/i/2027-0001/paid", {"paid_on": day})
        self.later(2027, 6, 13)  # 30 days
        self.assertEqual(state(), ["open"])
        self.later(2027, 6, 14)
        self.assertEqual(state(), ["overdue"])
        for day, reason in (
            ("", "Enter the day"),
            ("2027-06-15", "future"),
            ("x", "2027-05-14"),
            ("0207-06-01", "right?"),
        ):
            self.assertRefused(pay(day), reason, 422)
        self.assertEqual(self.money()["HALL"], ["309.58", "0.00", "309.58", "0.00"])
        self.assertRedirects(pay("2027-06-14"), "/i/2027-0001")
        self.assertEqual(state(), ["paid"])
        self.assertContains(self.guest.get("/i/2027-0001"), 'value="2027-06-14"')
        self.assertEqual(self.money()["HALL"], ["309.58", "309.58", "309.58", "0.00"])
        pay("")  # it was a mistake
        self.assertEqual(state(), ["overdue"])
        pay("2027-06-14")
        self.cancel("2027-0001")
        self.assertEqual(self.money()["HALL"], ["0.00", "0.00", "309.58", "-309.58"])

    def test_money(self):
        self.settings(surcharge="100")
        self.issue()
        self.cost(project="ROOF")
        rows = self.money()
        self.assertEqual(rows["HALL"], ["619.16", "0.00", "309.58", "309.58"])
        self.assertEqual(rows["ROOF"], ["0.00", "0.00", "51.25", "-51.25"])
        self.assertEqual(rows["all"], ["619.16", "0.00", "360.83", "258.33"])

    def test_pdf(self):
        self.settings(client_address="Gmina Łódź\nul. Piękna 1")
        self.cost("Wörter " * 60, amount="1")
        for number in range(60):
            self.cost(f"Item {number}", amount="1")
        invoice = self.issue()
        answer = self.guest.get("/i/2027-0001.pdf")
        self.assertEqual(answer["Content-Type"], "application/pdf")
        self.assertTrue(answer.content.startswith(b"%PDF"))
        self.assertEqual(pdf_of(invoice), pdf_of(invoice))
        try:
            from pypdf import PdfReader  # not needed to run the application
        except ImportError:
            return
        text = "\n".join(
            page.extract_text() for page in PdfReader(io.BytesIO(answer.content)).pages
        )
        for part in (
            "Invoice 2027-0001",
            "Łódź",
            "Piękna",
            "Item 59",
            invoice.net,
            invoice.tax_sum,
            invoice.total,
            str(date(2027, 5, 14)),
        ):
            self.assertIn(part, text)
