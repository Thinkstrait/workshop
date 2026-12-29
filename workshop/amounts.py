"""Money is kept in whole cents, so that sums are exact. Typed and shown like 1234.50, in German like
1.234,50."""

from decimal import Decimal

from .says import Money, comma, is_german


def show_money(cents):
    sign, whole, part = "-" if cents < 0 else "", abs(cents) // 100, abs(cents) % 100
    text = f"{whole:,}".replace(",", ".") + f",{part:02}" if is_german() else f"{whole}.{part:02}"
    money = Money(sign + text)
    money.cents = cents
    return money


def divide(number, by):
    """Rounded to a whole number; a half goes up. app.js does the same for the tax."""
    return (2 * number + by) // (2 * by)


def hundredths(number):
    """A percentage like 7.5 as a whole number: 750"""
    return int(Decimal(number) * 100)


def as_plain(number):
    """12.500 as 12.5"""
    return format(Decimal(number).normalize(), "f") if number else "0"


def shortest(number):
    """The same as people read it"""
    return comma(as_plain(number))
