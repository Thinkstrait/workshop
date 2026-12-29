"""Comparing two texts, and putting together what two people have made of the same one."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from workshop.says import say

LARGE = 25_000_000  # so many comparisons of two parts would take too long
AROUND = 3  # unchanged lines that are shown next to a change


def _changes(old, new):
    """[(begin and end in the old list, begin in the new one, what is there instead)]; and for what
    is the same [(place in the old list, place in the new one, how many)]"""
    begin = 0
    while begin < min(len(old), len(new)) and old[begin] == new[begin]:
        begin += 1
    end = 0
    while end < min(len(old), len(new)) - begin and old[-1 - end] == new[-1 - end]:
        end += 1
    a, b = old[begin : len(old) - end], new[begin : len(new) - end]
    if len(a) * len(b) > LARGE:
        codes = [("replace", 0, len(a), 0, len(b))]
    else:
        codes = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    changes, same = [], [(0, 0, begin)]
    for code, i1, i2, j1, j2 in codes:
        if code == "equal":
            same.append((begin + i1, begin + j1, i2 - i1))
        else:
            changes.append((begin + i1, begin + i2, begin + j1, b[j1:j2]))
    same.append((len(old) - end, len(new) - end, end))
    return changes, same


# Line by line


def compare(old, new):
    """The lines for the page: [(what, text)], what is "same", "removed" or "added". A long part
    without changes is only [("left out", how many lines)]."""
    old, new = old.split("\n"), new.split("\n")
    changes, _ = _changes(old, new)
    rows, done = [], 0
    for begin, end, _, instead in [*changes, (len(old), len(old), 0, [])]:
        same = old[done:begin]
        before = AROUND if done else 0  # after the last change
        after = AROUND if begin < len(old) or instead or end > begin else 0
        if len(same) > before + after + 1:
            rows += [("same", line) for line in same[:before]]
            rows.append((say("left out"), len(same) - before - after))
            same = same[len(same) - after :]
        rows += [("same", line) for line in same]
        rows += [("removed", line) for line in old[begin:end]]
        rows += [("added", line) for line in instead]
        done = end
    return rows


# Paragraph by paragraph


@dataclass
class Part:
    """A paragraph, a line of a list or of a table, or a heading; and what stands before it."""

    space: str
    text: str


_HEADING = re.compile(r"\s{0,3}#{1,6}\s")
_OWN_LINE = re.compile(r"\s*([-*+]|\d+[.)])\s|\s*\||\s{0,3}#{1,6}\s")


def _parts(text):
    """The parts, and the empty lines at the end. Put together again they are the same text."""
    parts, open_part, space = [], None, ""
    for number, line in enumerate(text.split("\n")):
        line_end = "\n" if number else ""
        if not line.strip():
            open_part = None
            space += line_end + line
        elif not open_part or _OWN_LINE.match(line) or _HEADING.match(open_part.text):
            open_part = Part(space + line_end, line)
            parts.append(open_part)
            space = ""
        else:
            open_part.text += line_end + line
    return parts, space


def merge(base, mine, theirs):
    """Two people have changed the same text. What comes out when both changes are made; None if
    they are in the same place, so that somebody has to decide."""
    (base, base_end), (mine, my_end), (theirs, their_end) = map(_parts, (base, mine, theirs))
    texts = [part.text for part in base]
    edits, spaces = [], {}
    for person, parts in enumerate((theirs, mine)):
        changes, same = _changes(texts, [part.text for part in parts])
        for begin, end, place, instead in changes:
            if end - begin == len(instead):  # each of them was changed on its own
                for i, part in enumerate(parts[place : place + len(instead)], begin):
                    edits.append((i, i + 1, person, [part]))
            else:
                edits.append((begin, end, person, parts[place : place + len(instead)]))
        for i, j, size in same:
            for k in range(size):
                if parts[j + k].space != base[i + k].space:  # mine come last, so they win
                    spaces[i + k] = parts[j + k].space
    edits = _in_order(edits)
    if edits is None:
        return None
    result, done = [], 0
    for begin, end, instead in [*edits, (len(base), len(base), [])]:
        result += [Part(spaces.get(i, base[i].space), base[i].text) for i in range(done, begin)]
        result += instead
        done = end
    for part in result[1:]:
        if "\n" not in part.space:  # it was the first one
            part.space = "\n\n"
    if result:
        result[0].space = mine[0].space if mine else ""
    end = my_end if my_end != base_end else their_end
    return "".join(part.space + part.text for part in result) + end


def _in_order(edits):
    """[(begin, end, new parts)] without what both have done, or None if two of them clash."""
    result = []
    for begin, end, person, instead in sorted(edits, key=lambda edit: edit[:3]):
        for other_begin, other_end, other_person, other in result:
            if person == other_person:
                continue
            texts = [part.text for part in instead], [part.text for part in other]
            if (begin, end) == (other_begin, other_end) and texts[0] == texts[1]:
                break  # the same change
            if begin < other_end and other_begin < end:
                return None
            if begin == end == other_begin == other_end:
                return None
            # Something new between two paragraphs, and the other one has also added something
            # there: nobody knows in which order.
            meets = begin == other_end or end == other_begin
            is_new = begin == end or other_begin == other_end
            grown = (
                max(len(instead) - (end - begin), 0),
                max(len(other) - (other_end - other_begin), 0),
            )
            if meets and is_new and all(grown):
                return None
        else:
            result.append((begin, end, person, instead))
    return [(begin, end, instead) for begin, end, _, instead in result]
