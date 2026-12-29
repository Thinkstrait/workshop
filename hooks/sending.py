"""Sends what hooks.note has written down. It happens beside everything else: a page is never slower
because another system is.

Of all processes of the server only one does it (whichever holds the lock file), so nothing is sent
twice. In it every hook has a thread of its own while there is something to send, so one slow
receiver doesn't hold up the others either. For one hook, one message is sent after the other; what is
about the same task waits until the earlier message has arrived or was given up, and what is about
other tasks overtakes it meanwhile."""

import fcntl
import hashlib
import hmac
import http.client
import logging
import os
import socket
import ssl
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from inbox.models import Message, Reason
from workshop.says import say

from .address import split
from .models import MOST_FAILURES, Hook, Sent
from .note import write_bodies

PAUSES = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30)]
SILENCE = 10  # seconds without a word from the receiver
LONGEST = 20  # seconds altogether, also if it answers letter by letter
LOOK = 0.5  # seconds
AT_ONCE = 50  # hooks

log = logging.getLogger("django.hooks")


def signature(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def post(address, body, secret, number):
    """Sends it once. Returns the status of the answer (None if there was none) and the problem."""
    hung_up = threading.Event()
    try:
        is_safe, host, port, path = split(address)
        if is_safe:
            context = ssl.create_default_context()
            line = http.client.HTTPSConnection(host, port, timeout=SILENCE, context=context)
        else:
            line = http.client.HTTPConnection(host, port, timeout=SILENCE)
        end = threading.Timer(LONGEST, _hang_up, [line, hung_up])
        end.daemon = True
        end.start()
        try:
            headers = {
                "Content-Type": "application/json",
                "User-Agent": "Workshop",
                "X-Signature": signature(secret, body),
                "X-Message": str(number),
                "Connection": "close",
            }
            line.request("POST", path, body, headers)
            status = line.getresponse().status
        finally:
            end.cancel()
            line.close()
    except TimeoutError:
        return None, say("It didn't answer in time.")
    except (OSError, http.client.HTTPException, ValueError) as why:
        if hung_up.is_set():
            return None, say("It didn't answer in time.")
        return None, (str(why) or type(why).__name__)[:300]
    if 200 <= status < 300:
        return status, ""
    # Nobody has promised that the message is welcome somewhere else, so it doesn't follow a redirect.
    return status, say("It answered with a redirect.") if status < 400 else say(
        "It answered with an error."
    )


def _hang_up(line, hung_up):
    hung_up.set()
    try:
        line.sock and line.sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _ready():
    """What can be sent now"""
    now = timezone.now()
    waiting = Sent.objects.filter(state=Sent.State.WAITING).exclude(body="")
    earlier = Sent.objects.filter(
        hook=OuterRef("hook"),
        about=OuterRef("about"),
        state=Sent.State.WAITING,
        pk__lt=OuterRef("pk"),
    )
    in_order = Q(hook__is_on=True) & ~Exists(earlier)
    by_hand = Q(hook__is_on=False, by_hand=True)
    return waiting.filter(in_order | by_hand, next_at__lte=now, hook__owner__is_active=True)


def send_next(hook):
    """hook: its number. Returns whether there was something to send."""
    row = _ready().filter(hook=hook).select_related("hook").order_by("pk").first()
    if not row:
        return False
    status, problem = post(row.hook.address, row.body.encode(), row.hook.secret, row.number)
    _write_down(row, status, problem)
    return True


def _write_down(row, status, problem):
    now = timezone.now()
    with transaction.atomic():
        hook = Hook.objects.filter(pk=row.hook_id).select_related("owner").first()
        if not hook:  # removed meanwhile
            return
        values = {"tried_at": now, "status": status, "problem": problem, "by_hand": False}
        attempts = row.attempts + 1
        if not problem:
            values |= {"state": Sent.State.ARRIVED}
        elif attempts > len(PAUSES) or (row.by_hand and not hook.is_on):
            values |= {"state": Sent.State.GIVEN_UP}
        else:
            values |= {"next_at": now + PAUSES[attempts - 1]}
        Sent.objects.filter(pk=row.pk).update(attempts=attempts, **values)
        if not problem:
            Hook.objects.filter(pk=hook.pk).exclude(failures=0).update(failures=0)
            return
        Hook.objects.filter(pk=hook.pk).update(failures=F("failures") + 1)
        if hook.is_on and hook.failures + 1 >= MOST_FAILURES:
            Hook.objects.filter(pk=hook.pk).update(is_on=False)
            _tell_owner(hook, status, problem)


def _tell_owner(hook, status, problem):
    """This isn't one of the messages that somebody can switch off."""
    answer = (
        say("The last answer was {status}.", status=status)
        if status
        else say("The last problem: {problem}", problem=problem)
    )
    Message.objects.create(
        user=hook.owner,
        reason=Reason.WAITING,
        hook=hook,
        day=timezone.localdate(),
        lines=[
            say(
                "It is switched off after {MOST_FAILURES} failures in a row. {answer}",
                MOST_FAILURES=MOST_FAILURES,
                answer=answer,
            ),
            say("What hasn't arrived is kept, and sent as soon as you switch it on again."),
        ],
    )


# The threads


class _Sender:
    def __init__(self):
        self.busy, self.lock = set(), threading.Lock()

    def look(self):
        """Starts a thread for every hook that has something to send and none yet"""
        # Messages without a text are left when the server stopped in the wrong moment.
        limit = timezone.now() - timedelta(seconds=5)
        if Sent.objects.filter(body="", state=Sent.State.WAITING, at__lt=limit).exists():
            write_bodies(before=limit)
        for hook in _ready().order_by().values_list("hook", flat=True).distinct():
            with self.lock:
                if hook in self.busy or len(self.busy) >= AT_ONCE:
                    continue
                self.busy.add(hook)
            threading.Thread(
                target=self._send, args=[hook], name=f"hook-{hook}", daemon=True
            ).start()

    def _send(self, hook):
        try:
            while send_next(hook):
                pass
        except Exception:
            log.exception(say("Sending has failed."))
            time.sleep(5)
        finally:
            connection.close()
            with self.lock:
                self.busy.discard(hook)


def _run():
    file = os.open(settings.DATA_DIR / "hooks.lock", os.O_RDWR | os.O_CREAT, 0o600)
    while True:  # until the process that does it now is gone
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(1)
    sender = _Sender()
    while True:
        try:
            sender.look()
        except Exception:
            log.exception(say("Looking for messages has failed."))
            connection.close()
            time.sleep(5)
        time.sleep(LOOK)


def start_sending():
    threading.Thread(target=_run, name="hooks", daemon=True).start()
