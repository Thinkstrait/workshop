"""How long something took: typed in many ways, kept in minutes, shown like 1:30."""

import re
from decimal import ROUND_HALF_UP, Decimal

from workshop.says import later

DAY = 24 * 60
HOW = later("like 1:30, 1.5 or 90m")


def read_minutes(text):
    """1:30, 1.5, 1,5 and 90m are all 90. None if it can't be understood. app.js does the same."""
    text = text.strip().lower()
    if match := re.fullmatch(r"([0-9]{1,6}):([0-5][0-9])", text):
        return int(match[1]) * 60 + int(match[2])
    if match := re.fullmatch(r"([0-9]{1,8})\s*m(?:in)?", text):
        return int(match[1])
    match = re.fullmatch(r"([0-9]{0,6})(?:[.,]([0-9]{0,12}))?\s*h?", text)
    if match and (match[1] or match[2]):
        return in_minutes(Decimal(f"{match[1] or 0}.{match[2] or 0}"))
    return None


def in_minutes(hours):
    return int((hours * 60).quantize(Decimal(1), ROUND_HALF_UP))


def show(minutes):
    sign, minutes = "-" if minutes < 0 else "", abs(minutes)
    return f"{sign}{minutes // 60}:{minutes % 60:02}"


def as_decimal(minutes):
    """Hours with two digits after the point, for a spreadsheet"""
    return str((Decimal(minutes) / 60).quantize(Decimal("0.01"), ROUND_HALF_UP))
