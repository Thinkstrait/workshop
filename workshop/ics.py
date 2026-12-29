"""Files for the calendar on a phone or computer."""

import re
from datetime import UTC, date, timedelta

from django.http import HttpResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac


class CalendarFile:
    def __init__(self, request):
        self.request = request
        self.home = salted_hmac("tasks.calendar", "home").hexdigest()[:16]
        self.now = _moment(timezone.now())
        self.lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Workshop//Calendar//EN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            "X-WR-CALNAME:Workshop",
        ]

    def add(self, kind, number, title, when, about, path, *more):
        """when: the lines of all_day() or at_time()"""
        self.lines += [
            "BEGIN:VEVENT",
            f"UID:{kind}-{number}@{self.home}",
            f"DTSTAMP:{self.now}",
            *when,
            f"SUMMARY:{escaped(title)}",
            f"DESCRIPTION:{escaped(about)}",
            f"URL:{self.request.build_absolute_uri(path)}",
            *more,
            "END:VEVENT",
        ]

    def answer(self, name, how="inline"):
        return HttpResponse(
            "".join(f"{_folded(line)}\r\n" for line in [*self.lines, "END:VCALENDAR"]),
            content_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'{how}; filename="{name}"'},
        )


def all_day(first, last):
    """Whole days"""
    lines = [f"DTSTART;VALUE=DATE:{_compact(first)}"]
    if last < date.max:  # this is the day after it, and without it one day long
        lines.append(f"DTEND;VALUE=DATE:{_compact(last + timedelta(days=1))}")
    return lines


def at_time(begin, minutes):
    """begin: as on the clock of the workshop"""
    begin = timezone.make_aware(begin).astimezone(UTC)
    end = begin + timedelta(minutes=minutes)
    return [f"DTSTART:{_moment(begin)}", f"DTEND:{_moment(end)}"]


def _moment(time):
    return f"{time.astimezone(UTC):%Y%m%dT%H%M%S}Z"


def _compact(day):
    return day.isoformat().replace("-", "")


def escaped(text):
    text = "".join(char for char in text if char == "\n" or ord(char) >= 32)
    return re.sub(r"([\\;,])", r"\\\1", text).replace("\n", "\\n")


def _folded(line):
    """No line has more than 75 bytes; the next one goes on after a space."""
    parts, size = [""], 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            parts.append(" ")
            size = 1
        parts[-1] += char
        size += width
    return "\r\n".join(parts)
