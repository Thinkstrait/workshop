"""Which passwords are good enough. Everything that sets one asks here; those that are there already
are never looked at again."""

import re
from functools import cache

from django.contrib.auth.password_validation import CommonPasswordValidator
from django.core.exceptions import ValidationError

from workshop.says import say

SHORTEST = 10
SHORTEST_PART = 3  # letters of a part of a name that counts


@cache
def _common():
    return CommonPasswordValidator().passwords


def _parts(name, email):
    """What must not be in it"""
    names = {name, "".join(name.split()), *re.split(r"[\W_]+", name)}
    local = email.partition("@")[0]
    emails = {email, local, *re.split(r"[\W_]+", local)}
    long_enough = lambda parts: {
        one for part in parts if len(one := part.casefold()) >= SHORTEST_PART
    }
    return long_enough(names), long_enough(emails)


def refusal_of(password, name, email):
    """Why somebody with this name and e-mail address can't have it, None if they can"""
    if len(password) < SHORTEST:
        return say("The password needs at least {SHORTEST} characters.", SHORTEST=SHORTEST)
    folded = password.casefold()
    if folded.strip() in _common():
        return say("This password is one of the most common ones. Choose another one.")
    names, emails = _parts(name, email)
    if any(part in folded for part in names):
        return say("The password can't contain your name.")
    if any(part in folded for part in emails):
        return say("The password can't contain your e-mail address.")
    return None


class Validator:
    """The same rules for `manage.py changepassword`"""

    def validate(self, password, user=None):
        if reason := refusal_of(password, user.name if user else "", user.email if user else ""):
            raise ValidationError(reason)

    def get_help_text(self):
        return say("At least {SHORTEST} characters.", SHORTEST=SHORTEST)
