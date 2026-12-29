"""Making, cancelling and paying invoices. Call everything that changes something inside a
transaction: that takes the write lock, so no number is given twice and none is left out."""

from dataclasses import dataclass, field

from django.db.models import Max
from django.utils import timezone
from django.utils.crypto import salted_hmac

from hooks.note import Event, note
from hours.amounts import show
from hours.models import Entry
from tasks.fields import as_text
from tasks.services import Refused
from workshop.amounts import divide, hundredths, shortest, show_money
from workshop.says import comma, say

from .costs import Rates, cost_of
from .models import BilledHours, Cost, Invoice, InvoiceLine


@dataclass
class ProposedLine:
    key: str  # what the page sends when it is ticked
    text: str = ""
    cost_cents: int = 0
    cents: int = 0  # with the surcharge
    minutes: int = 0
    hours: list = field(default_factory=list)  # [(number of the entry, cents)]
    cost: int | None = None  # the number of the other cost, if it is one
    use: bool = True

    @property
    def cost_text(self):
        return show_money(self.cost_cents)

    @property
    def sum(self):
        return show_money(self.cents)


class Proposal:
    """Everything of the project from these days that isn't on an invoice yet: the hours grouped by
    person and kind of work, and each other cost."""

    def __init__(self, project, first, last):
        self.project, self.first, self.last = project, first, last
        self.no_rate = set()  # names
        self.lines = [*self._hours(), *self._costs()]
        for line in self.lines:
            line.cents = divide(line.cost_cents * (10_000 + hundredths(project.surcharge)), 10_000)

    def _hours(self):
        rates, lines = Rates(), {}
        entries = Entry.objects.filter(
            task__project=self.project, day__range=(self.first, self.last), billed=None
        ).select_related("user", "kind", "billed")
        for entry in entries.order_by("user__name", "user__email", "kind", "day", "pk"):
            key = f"h-{entry.user_id}-{entry.kind_id}"
            line = lines.setdefault(key, ProposedLine(key))
            cost = cost_of(entry, self.project.pk, rates)
            line.hours.append((entry.pk, cost.cents))
            line.minutes += entry.minutes
            line.cost_cents += cost.cents
            line.text = say(
                "{name}, {kind}: {time} hours",
                name=entry.user.name,
                kind=entry.kind,
                time=show(line.minutes),
            )
            if not cost.known:
                self.no_rate.add(entry.user.name)
        return lines.values()

    def _costs(self):
        costs = Cost.objects.filter(
            project=self.project, day__range=(self.first, self.last), line=None
        )
        for cost in costs.order_by("day", "pk"):
            # Not the price: with a surcharge, the client would see what it was.
            text = say("{day} {text}", day=cost.day, text=cost.text)
            if cost.unit or cost.amount != 1:
                amount, unit = comma(as_text(cost.amount)), f" {cost.unit}".rstrip()
                text = say(
                    "{day} {text}, {amount}{unit}",
                    day=cost.day,
                    text=cost.text,
                    amount=amount,
                    unit=unit,
                )
            yield ProposedLine(f"c-{cost.pk}", text, cost.cents, cost=cost.pk)

    @property
    def fingerprint(self):
        """To see whether it is still what somebody has looked at."""
        project = self.project
        seen = (
            [(line.key, line.text, line.cents, line.hours) for line in self.lines],
            hundredths(project.tax),
            project.client_address,
        )
        return salted_hmac("money.Proposal", repr(seen)).hexdigest()

    def tick(self, keys):
        for line in self.lines:
            line.use = line.key in keys

    # The sums of the lines that are ticked

    @property
    def net_cents(self):
        return sum(line.cents for line in self.lines if line.use)

    @property
    def tax_cents(self):
        return divide(self.net_cents * self.tax_hundredths, 10_000)

    @property
    def tax_hundredths(self):
        return hundredths(self.project.tax)

    @property
    def tax_text(self):
        return shortest(self.project.tax)

    @property
    def surcharge_text(self):
        return shortest(self.project.surcharge) if self.project.surcharge else ""

    @property
    def net(self):
        return show_money(self.net_cents)

    @property
    def tax_sum(self):
        return show_money(self.tax_cents)

    @property
    def total(self):
        return show_money(self.net_cents + self.tax_cents)


def _next_number():
    today = timezone.localdate()
    last = Invoice.objects.filter(year=today.year).aggregate(last=Max("count"))["last"]
    return {"year": today.year, "count": (last or 0) + 1, "date": today}


def issue(user, proposal):
    """The ticked lines of a proposal that was made in the same transaction"""
    lines = [line for line in proposal.lines if line.use]
    if not lines:
        raise Refused((None, say("Tick at least one line for the invoice.")))
    project = proposal.project
    invoice = Invoice.objects.create(
        **_next_number(),
        project=project,
        first=proposal.first,
        last=proposal.last,
        project_name=project.name,
        client_address=project.client_address,
        tax=project.tax,
        net_cents=proposal.net_cents,
        tax_cents=proposal.tax_cents,
        issued_by=user,
    )
    for line in lines:
        made = InvoiceLine.objects.create(invoice=invoice, text=line.text, cents=line.cents)
        BilledHours.objects.bulk_create(
            BilledHours(entry_id=entry, line=made, cents=cents) for entry, cents in line.hours
        )
        if line.cost:
            Cost.objects.filter(pk=line.cost).update(line=made)
    note(Event.INVOICE_ISSUED, project, invoice.pk)
    return invoice


def cancel(user, invoice):
    """Returns the cancellation. The hours and costs can be changed and put on an invoice again."""
    if invoice.cancels_id:
        raise Refused((None, say("This is a cancellation itself, so it can't be cancelled.")))
    if invoice.cancellation:
        raise Refused(
            (
                None,
                say(
                    "This invoice is cancelled already, by {cancellation}.",
                    cancellation=invoice.cancellation,
                ),
            )
        )
    made = Invoice.objects.create(
        **_next_number(),
        project=invoice.project,
        first=invoice.first,
        last=invoice.last,
        project_name=invoice.project_name,
        client_address=invoice.client_address,
        tax=invoice.tax,
        net_cents=-invoice.net_cents,
        tax_cents=-invoice.tax_cents,
        cancels=invoice,
        issued_by=user,
    )
    lines = list(invoice.lines.all())
    InvoiceLine.objects.bulk_create(
        InvoiceLine(invoice=made, text=line.text, cents=-line.cents) for line in lines
    )
    BilledHours.objects.filter(line__in=lines).delete()
    Cost.objects.filter(line__in=lines).update(line=None)
    note(Event.INVOICE_ISSUED, invoice.project, made.pk)
    return made


def set_paid(invoice, day):
    """day: None if it isn't paid after all"""
    if not invoice.counts:
        raise Refused((None, say("A cancelled invoice can't be paid.")))
    if day and day > timezone.localdate():
        raise Refused(
            ("paid_on", say("{day} is in the future. Enter it when it is paid.", day=day))
        )
    if not day and not invoice.paid_on:
        raise Refused(("paid_on", say("Enter the day on which it was paid.")))
    invoice.paid_on = day
    invoice.save(update_fields=["paid_on"])
