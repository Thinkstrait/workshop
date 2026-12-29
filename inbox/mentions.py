"""Who is meant by an @ in a text."""

import re
from collections import defaultdict

from people.models import User
from workshop.search import fold


def _key(name):
    return " ".join(fold(name).split())


def mentioned(text, before=""):
    """[[people]] for each name that stands behind an @ in the text and didn't in the one before.
    It is a list for each name, because people can share one. Also people who can't sign in any
    more are found: then somebody else with a shorter name isn't meant."""
    if "@" not in text:
        return []
    people = defaultdict(list)
    for person in User.objects.staff():
        if key := _key(person.name):
            people[key].append(person)
    # Of several names that begin alike, the longest one that fits: so that one comes first.
    names = sorted(people, key=len, reverse=True)
    words = (r"[^\S\n]+".join(map(re.escape, name.split())) for name in names)
    # In an e-mail address or a link it isn't meant, but in _@Wim_ it is.
    pattern = re.compile(rf"(?:(?<=_)|(?<![\w/]))@({'|'.join(words)})(?![^\W_])")

    def keys(source):
        return dict.fromkeys(_key(match[1]) for match in pattern.finditer(fold(source)))

    old = keys(before)
    return [people[key] for key in keys(text) if key not in old]
