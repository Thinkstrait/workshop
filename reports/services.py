"""The only way to change a status report. Call everything inside a transaction."""

from django.utils import timezone

from tasks.services import ChangedMeanwhile, Refused
from workshop.says import say, word

from .figures import figures_of
from .models import ASPECTS, Colour, Report

WRITTEN = [*ASPECTS, "why_better", "text", "next_steps"]


def new_report(project, user, values):
    """values: {one of WRITTEN: value}. The figures are those of now."""
    report = Report(project=project, written_by=user, **figures_of(project))
    return _write(report, values)


def change_report(report, seen_version, values):
    _check_draft(report)
    if seen_version != report.version:
        raise ChangedMeanwhile
    report.version += 1
    return _write(report, values)


def _write(report, values):
    for name in WRITTEN:
        setattr(report, name, values[name])
    _check_reason(report)
    report.save()
    return report


def _check_reason(report):
    if report.why_better:
        return
    for aspect in ("time", "money"):
        chosen, suggested = getattr(report, aspect), getattr(report, f"suggested_{aspect}")
        if Colour(chosen).rank < Colour(suggested).rank:
            raise Refused(
                (
                    "why_better",
                    say(
                        "{aspect}: {chosen} is better than what the figures suggest, {suggested}. Please say why.",
                        aspect=word(aspect.capitalize()),
                        chosen=word(chosen),
                        suggested=word(suggested),
                    ),
                )
            )


def take_new_figures(report):
    """The texts and colours stay, and are looked at again when it is saved or published."""
    _check_draft(report)
    for name, value in figures_of(report.project).items():
        setattr(report, name, value)
    report.version += 1
    report.save()


def publish(report, user):
    _check_draft(report)
    _check_reason(report)
    report.published_at, report.published_by = timezone.now(), user
    report.save()


def delete_draft(report):
    _check_draft(report)
    report.delete()


def _check_draft(report):
    if not report.is_draft:
        raise Refused((None, say("This report is published, so it can't be changed any more.")))
