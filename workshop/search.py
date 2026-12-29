"""Searching for words, in upper or lower case, in any language."""

import re
import unicodedata
from functools import lru_cache, reduce
from operator import and_, or_

from django.db.models import Q


def split_words(text):
    return text.split()[:20]  # more would only make a very long query


def words_in(text, *fields):
    """A filter: every word of the text occurs in at least one of the fields."""
    return reduce(
        and_,
        (
            reduce(or_, (Q(**{f"{f}__icontains": word}) for f in fields))
            for word in split_words(text)
        ),
        Q(),
    )


def fold(text):
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", str(text)).casefold())


@lru_cache(maxsize=256)
def _compile(pattern, escape):
    parts, chars = [], iter(fold(pattern))
    for char in chars:
        if char == escape:
            parts.append(re.escape(next(chars, "")))
        else:
            parts.append({"%": ".*", "_": "."}.get(char) or re.escape(char))
    return re.compile("".join(parts), re.DOTALL)


def _like(pattern, value, escape=None):
    if pattern is None or value is None:
        return None
    return _compile(pattern, escape).fullmatch(fold(value)) is not None


def teach_sqlite_unicode(connection, **kwargs):
    """SQLite's own LIKE only knows the case of A-Z; "Dächer" must also find "DÄCHER"."""
    if connection.vendor == "sqlite":
        for arguments in (2, 3):
            connection.connection.create_function("like", arguments, _like, deterministic=True)
