"""The second step of signing in: six digits from an app on the phone (TOTP, RFC 6238), or a spare code.

Codes change every 30 seconds. The clocks of the phone and the server can differ a bit, so the code
before and the one after also count. A code that was used, and those before it, don't work again."""

import base64
import hashlib
import hmac
import struct
import time
from secrets import choice, token_bytes
from urllib.parse import quote, urlencode

import segno
from django.utils.crypto import salted_hmac

from .models import SpareCode

SECONDS = 30
NAME = "Workshop"  # as the app shows it
SPARE_CODES = 8
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike


def new_secret():
    return base64.b32encode(token_bytes(20)).decode()


def address_of(secret, user):
    """What is in the QR code"""
    label = quote(f"{NAME}:{user.email}")
    return f"otpauth://totp/{label}?{urlencode({'secret': secret, 'issuer': NAME})}"


def picture_of(secret, user):
    """The QR code, for the src of an <img>"""
    return segno.make(address_of(secret, user), error="m").png_data_uri(scale=6, border=4)


def code_at(secret, number):
    """number: of the half minute since 1970"""
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", number), hashlib.sha1).digest()
    place = digest[-1] & 15
    value = struct.unpack(">I", digest[place : place + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06}"


def _tidy(typed):
    return "".join(char for char in typed.lower() if char.isalnum())


def number_of(secret, typed, used=0):
    """The number of the half minute that this code belongs to, None if it isn't right"""
    typed, now = _tidy(typed), int(time.time()) // SECONDS
    for number in (now, now - 1, now + 1):
        if number > used and hmac.compare_digest(code_at(secret, number).encode(), typed.encode()):
            return number
    return None


def _digest(user, code):
    return salted_hmac("people.SpareCode", f"{user.pk}:{code}", algorithm="sha256").hexdigest()


def new_spare_codes(user):
    """Replaces those that there are. They are shown once, only their digests are kept."""
    codes = ["".join(choice(LETTERS) for _ in range(10)) for _ in range(SPARE_CODES)]
    user.spare_codes.all().delete()
    SpareCode.objects.bulk_create(
        SpareCode(user=user, digest=_digest(user, code)) for code in codes
    )
    return [f"{code[:5]}-{code[5:]}" for code in codes]


def use(user, typed):
    """Whether this is a right code. If it is, it is used up. Call it inside a transaction, with the
    user as they are in the database now."""
    if number := number_of(user.second_step, typed, user.second_step_used):
        user.second_step_used = number
        user.save(update_fields=["second_step_used"])
        return True
    return bool(user.spare_codes.filter(digest=_digest(user, _tidy(typed))).delete()[0])


def switch_on(user, secret, number):
    """number: of the code with which it was confirmed"""
    user.second_step, user.second_step_used = secret, number
    user.save(update_fields=["second_step", "second_step_used"])
    return new_spare_codes(user)


def switch_off(user):
    user.second_step, user.second_step_used = "", 0
    user.save(update_fields=["second_step", "second_step_used"])
    user.spare_codes.all().delete()
