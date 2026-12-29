"""How often a key is used. For each key there is a small file with the times of its last requests:
so reading with a key never has to wait for somebody who writes into the database, and all
processes of the server count together."""

import fcntl
import math
import os
import time
from array import array
from datetime import datetime

from django.conf import settings
from django.utils import timezone

MOST = 100
SECONDS = 60


def _path(key):
    return settings.USAGE_ROOT / key.digest[:32]


def count(key):
    """Counts one request, if it is allowed. Returns how many are left now, and in how many
    seconds the next one is possible: 0, if this one was."""
    settings.USAGE_ROOT.mkdir(parents=True, exist_ok=True)
    file = os.open(_path(key), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(file, fcntl.LOCK_EX)
        now = time.time()
        times = _read(file)
        # A clock that was set back must not lock somebody out.
        recent = array("d", (one for one in times if now - SECONDS < one <= now))
        if len(recent) >= MOST:
            return 0, max(1, math.ceil(recent[0] + SECONDS - now))
        recent.append(now)
        content = recent.tobytes()
        os.pwrite(file, content, 0)
        os.ftruncate(file, len(content))
        return MOST - len(recent), 0
    finally:
        os.close(file)


def _read(file):
    content = os.pread(file, MOST * 8, 0)
    times = array("d")
    times.frombytes(content[: len(content) // 8 * 8])
    return times


def last_used(key):
    """Moment, or None"""
    try:
        file = os.open(_path(key), os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(file, fcntl.LOCK_SH)
        times = _read(file)
    finally:
        os.close(file)
    if not times:
        return None
    return datetime.fromtimestamp(times[-1], timezone.get_current_timezone())


def forget(key):
    _path(key).unlink(missing_ok=True)
