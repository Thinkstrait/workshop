"""What a program has sent, checked for its form: the names, and whether a text is a text. Whether
the values are right is decided by the same forms and services as on the pages."""

import json
from decimal import Decimal, InvalidOperation

from tasks.services import Refused

MOST_DIGITS = 30


def _decimal(text):
    number = Decimal(text)
    if number and abs(number.adjusted()) > MOST_DIGITS:
        raise ValueError(f"{text[:40]} is too large or too small")
    return number


def _no_number(text):
    raise ValueError(f"{text} isn't a number")


def read_json(text):
    return json.loads(text, parse_float=_decimal, parse_constant=_no_number)


def body_of(request):
    """The JSON object in the body"""
    try:
        given = read_json(request.body.decode("utf-8-sig"))
        json.dumps(given, ensure_ascii=False, default=str).encode()  # no halves of characters
    except (ValueError, InvalidOperation, RecursionError) as why:
        raise Refused((None, f"The body isn't JSON that can be read: {why}.")) from None
    if not isinstance(given, dict):
        raise Refused((None, 'The body must be a JSON object, like {"title": "Sweep the hall"}.'))
    return given


def only(given, names, what):
    """Something that is misspelled must not be passed over in silence."""
    for name in given:
        if name not in names:
            raise Refused(
                (name[:100], f"There is no “{name[:100]}” in {what}. Possible: {', '.join(names)}.")
            )


def text_of(given, name, default=""):
    """null is the same as an empty text."""
    value = given.get(name, default)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Refused((name, f"{name}: this must be a text in quotes."))
    return value


def loose_text_of(given, name):
    """A number is taken as well, with or without quotes."""
    value = given.get(name)
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise Refused((name, f"{name}: this must be a number or a text."))
    return str(value)


def yes_or_no(given, name):
    value = given.get(name, False)
    if not isinstance(value, bool):
        raise Refused((name, f"{name}: this must be true or false."))
    return value


def whole_number(given, name, missing):
    value = given.get(name)
    if value is None:
        raise Refused((name, missing))
    text = loose_text_of(given, name).strip()
    if not (text.isascii() and text.isdigit() and len(text) < 19):
        raise Refused((name, f"{name}: this must be a whole number."))
    return int(text)
