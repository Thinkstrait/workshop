"""Rates, other costs, budgets and invoices. Only managers of a project and the administrator may
ever see anything of it: whoever shows it asks projects.access first.

All money is in whole cents, see workshop.amounts. What something costs is worked out in
money.costs; money.invoices is the only way to make an invoice, and to cancel one."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from hours.models import Entry
from projects.models import Project
from tasks.models import Task
from workshop.amounts import divide, shortest, show_money
from workshop.says import SaidField, later

DAYS_TO_PAY = 30


class Rate(models.Model):
    """What an hour of a person costs, from this day until the next one of these."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    # None: in all projects where the person has no rate of their own for the project
    project = models.ForeignKey(Project, null=True, on_delete=models.CASCADE, related_name="+")
    valid_from = models.DateField()
    cents = models.PositiveBigIntegerField()

    class Meta:
        ordering = [
            "user__name",
            "user__email",
            F("project__key").asc(nulls_first=True),
            "-valid_from",
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "project", "valid_from"], name="one_project_rate_per_day"
            ),
            models.UniqueConstraint(
                fields=["user", "valid_from"], condition=Q(project=None), name="one_rate_per_day"
            ),
        ]

    @property
    def text(self):
        return show_money(self.cents)


class Kind(models.TextChoices):
    WORK = "work", later("work")
    MATERIAL = "material", later("material")
    MACHINES = "machines", later("machines")
    FIRMS = "outside firms", later("outside firms")


COST_KINDS = [choice for choice in Kind.choices if choice[0] != Kind.WORK]


class BudgetLine(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="budget_lines")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind)
    cents = models.PositiveBigIntegerField()

    class Meta:
        ordering = ["pk"]

    @property
    def text(self):
        return show_money(self.cents)


class Invoice(models.Model):
    """Never changed after it was made, except for the day on which it was paid. So it has
    everything itself that stands on it, also what can be changed elsewhere later."""

    OPEN, PAID, OVERDUE, CANCELLED = "open", "paid", "overdue", "cancelled"

    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="invoices")
    # Together they are the number. In each year it goes up by one, for all projects together.
    year = models.PositiveIntegerField()
    count = models.PositiveIntegerField()
    date = models.DateField()
    first = models.DateField()  # the period
    last = models.DateField()
    project_name = models.CharField(max_length=200)
    client_address = models.TextField(blank=True)
    tax = models.DecimalField(max_digits=5, decimal_places=2)  # percent
    net_cents = models.BigIntegerField()
    tax_cents = models.BigIntegerField()
    paid_on = models.DateField(null=True)
    # If this is a cancellation: of which one. Its amounts are the same, but negative.
    cancels = models.OneToOneField(
        "self", null=True, on_delete=models.PROTECT, related_name="cancelled_by"
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    issued_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year", "-count"]
        constraints = [
            models.UniqueConstraint(fields=["year", "count"], name="every_number_once"),
            models.CheckConstraint(
                condition=Q(paid_on=None) | Q(cancels=None), name="cancellation_is_not_paid"
            ),
        ]

    def __str__(self):
        return self.number

    @property
    def number(self):
        return f"{self.year}-{self.count:04}"

    @property
    def net(self):
        return show_money(self.net_cents)

    @property
    def tax_sum(self):
        return show_money(self.tax_cents)

    @property
    def total_cents(self):
        return self.net_cents + self.tax_cents

    @property
    def total(self):
        return show_money(self.total_cents)

    @property
    def tax_text(self):
        return shortest(self.tax)

    @property
    def cancellation(self):
        """The invoice that has cancelled this one, or None"""
        return getattr(self, "cancelled_by", None)

    @property
    def counts(self):
        """Neither cancelled nor a cancellation"""
        return self.cancels_id is None and self.cancellation is None

    @property
    def state(self):
        if not self.counts:
            return self.CANCELLED
        if self.paid_on:
            return self.PAID
        late = (timezone.localdate() - self.date).days > DAYS_TO_PAY
        return self.OVERDUE if late else self.OPEN


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    text = SaidField()
    cents = models.BigIntegerField()  # with the surcharge

    class Meta:
        ordering = ["pk"]

    @property
    def sum(self):
        return show_money(self.cents)


class BilledHours(models.Model):
    """This entry is on an invoice: hours.services doesn't let anybody change it any more, and its
    cost stays what it was then. When the invoice is cancelled, this disappears."""

    entry = models.OneToOneField(Entry, on_delete=models.PROTECT, related_name="billed")
    line = models.ForeignKey(InvoiceLine, on_delete=models.PROTECT, related_name="hours")
    cents = models.PositiveBigIntegerField()  # without the surcharge


class Cost(models.Model):
    """Material, a machine or an outside firm."""

    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="costs")
    # A task with costs can't be deleted, see tasks.services.
    task = models.ForeignKey(Task, null=True, on_delete=models.PROTECT, related_name="costs")
    day = models.DateField()
    text = models.CharField(max_length=500)
    kind = models.CharField(max_length=20, choices=COST_KINDS)
    amount = models.DecimalField(max_digits=10, decimal_places=3)
    unit = models.CharField(max_length=50, blank=True)
    price = models.PositiveBigIntegerField()  # per unit, in cents
    # On an invoice: then it can't be changed. Empty again when that is cancelled.
    line = models.ForeignKey(InvoiceLine, null=True, on_delete=models.PROTECT, related_name="costs")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-day", "-pk"]

    @property
    def cents(self):
        return divide(int(self.amount * 1000) * self.price, 1000)

    @property
    def sum(self):
        return show_money(self.cents)

    @property
    def price_text(self):
        return show_money(self.price)

    @property
    def amount_text(self):
        return f"{shortest(self.amount)} {self.unit}".strip()
