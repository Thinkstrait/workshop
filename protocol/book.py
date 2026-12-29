"""Writing the protocol and checking it.

DATA_DIR/protocol.jsonl has one entry per line, the oldest first:

{"n": 7, "at": "2027-05-14T08:30:00+00:00", "kind": "rights", "person": 1,
 "text": "{who} is now {role} in {project}.", "with": {"who": {"person": 5}, ...}, "seal": "9f2c..."}

There are only the numbers of people in it, never a name or an address: nothing in it has to be
changed when somebody's account is deleted.

Each seal is made of the entry, the seal before it, and a secret in the database. So nobody can change,
add, move or remove a line by hand without breaking the row of seals from there on; and how many
entries there are is also kept in the database, so a missing end is noticed as well."""

import hashlib
import hmac
import json
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from secrets import token_hex

from django.conf import settings
from django.db import transaction

from people.models import Team, User
from workshop import says
from workshop.says import say

from .models import Chain, Kind, Pending

SEAL = re.compile(rb', "seal": "([0-9a-f]{64})"\}\n')
UNREADABLE = say("This entry can't be read.")
LENGTH = len(', "seal": ""}\n') + 64

# Whether something was noted while this request was answered, see protocol.middleware
noted = ContextVar("noted", default=False)
# Who is signed in, for protocol.watching
acting = ContextVar("acting", default=None)


def note(kind, person, message):
    """Call it inside the transaction of the change. person: who has done it, or None. message: made
    with say(). For somebody it is about, give the User itself as a value and not the name."""
    Pending.objects.create(kind=Kind(kind), person=person and person.pk, about=_packed(message))
    noted.set(True)


def _packed(value):
    if isinstance(value, User):
        return {"person": value.pk}
    if isinstance(value, Team):  # its name can have the name of a person in it
        return {"team": value.pk}
    if isinstance(value, says.Said):
        return {"text": value.message, "with": {k: _packed(v) for k, v in value.values.items()}}
    if isinstance(value, says.Joined):
        return {"join": [_packed(part) for part in value.parts], "between": value.between}
    return says.pack(value)


def _line(number, entry, chain_secret, before):
    body = {
        "n": number,
        "at": entry.at.isoformat(),
        "kind": entry.kind,
        "person": entry.person,
        "text": entry.about["text"],
        "with": entry.about["with"],
    }
    body = json.dumps(body, ensure_ascii=False).encode()
    seal = _seal(chain_secret, before, body)
    return body[:-1] + f', "seal": "{seal}"}}\n'.encode(), seal


def _seal(secret, before, body):
    return hmac.new(secret.encode(), before.encode() + body, hashlib.sha256).hexdigest()


def write_down():
    """Puts what is pending into the file. If the computer stops in the middle of it, the next time
    does the rest."""
    with transaction.atomic():
        pending = list(Pending.objects.all())
        if not pending:
            return
        chain = Chain.objects.first() or Chain(secret=token_hex(32))
        lines = b""
        for entry in pending:
            chain.count += 1
            line, chain.seal = _line(chain.count, entry, chain.secret, chain.seal)
            lines += line
        chain.size = _append(chain.size, lines)
        chain.save()
        Pending.objects.filter(pk__in=[entry.pk for entry in pending]).delete()


def _append(size, lines):
    """size: how long the file has to be before. Returns how long it is now."""
    with os.fdopen(os.open(settings.PROTOCOL, os.O_RDWR | os.O_CREAT, 0o600), "r+b") as file:
        there = file.seek(0, os.SEEK_END)
        if size < there <= size + len(lines):
            file.seek(size)
            if lines.startswith(written := file.read()):  # by us, but the transaction didn't end
                lines = lines[len(written) :]
        elif there:
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":  # somebody was here; at least our own lines stay readable
                lines = b"\n" + lines
        file.seek(0, os.SEEK_END)
        file.write(lines)
        file.flush()
        os.fsync(file.fileno())
        return file.tell()


def first_wrong():
    """The number of the first entry that isn't right, or None"""
    write_down()
    with transaction.atomic():  # nobody writes now, so both belong together
        chain = Chain.objects.first() or Chain()
        there = settings.PROTOCOL.stat().st_size if settings.PROTOCOL.exists() else 0
    before, number = "", 0
    for number, line in enumerate(_lines(there), start=1):
        seal = SEAL.fullmatch(line[-LENGTH:])
        if number > chain.count or not seal:
            return number
        body = line[:-LENGTH] + b"}"
        if not hmac.compare_digest(_seal(chain.secret, before, body), seal[1].decode()):
            return number
        before = seal[1].decode()
    return number + 1 if number < chain.count else None


def _lines(end):
    """Those before this place in the file"""
    if not end:
        return
    with open(settings.PROTOCOL, "rb") as file:
        while end > 0 and (line := file.readline(end)):
            end -= len(line)
            yield line


# Reading it


@dataclass
class Entry:
    number: int
    at: datetime | None
    kind: str
    person: int | None
    about: object  # text with the numbers of people in it

    @property
    def people(self):
        found = {self.person} if self.person else set()
        _collect(self.about, found)
        return found

    def text(self, people):
        """people: {number: User}"""
        return _unpacked(self.about, people)


def _is(value, what):
    """Whether it stands for a person or a team"""
    return isinstance(value, dict) and value.keys() == {what} and isinstance(value[what], int)


def _collect(value, found):
    if isinstance(value, list):
        for one in value:
            _collect(one, found)
    elif isinstance(value, dict):
        if _is(value, "person"):
            found.add(value["person"])
        else:
            for one in value.values():
                _collect(one, found)


def _unpacked(value, people):
    if _is(value, "person"):
        return people[value["person"]].name if value["person"] in people else str(value["person"])
    if _is(value, "team"):
        there = Team.objects.filter(pk=value["team"]).values_list("name", flat=True)
        return there.first() or str(value["team"])
    if isinstance(value, dict) and value.keys() == {"text", "with"}:
        return say(value["text"], **{k: _unpacked(v, people) for k, v in value["with"].items()})
    if isinstance(value, dict) and value.keys() == {"join", "between"}:
        return says.listed([_unpacked(one, people) for one in value["join"]], value["between"])
    return says.unpack(value)


def entries():
    """All of them as they are in the file, the oldest first. What somebody has made unreadable is an
    entry as well, but an empty one."""
    write_down()
    size = settings.PROTOCOL.stat().st_size if settings.PROTOCOL.exists() else 0
    for number, line in enumerate(_lines(size), start=1):
        try:
            found = json.loads(line)
            person = found["person"]
            if not isinstance(person, (int, type(None))):
                raise ValueError
            about = {"text": str(found["text"]), "with": dict(found["with"])}
            entry = Entry(
                number, datetime.fromisoformat(found["at"]), str(found["kind"]), person, about
            )
            entry.at.astimezone()
            _ = entry.people, entry.text({})
            yield entry
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            yield Entry(number, None, "", None, _packed(UNREADABLE))
