"""A CSV file as spreadsheets and other programs write it: with commas, semicolons or tabs, in one of
the usual encodings, with quotes and line breaks in the fields."""

import csv
import io
import re
import unicodedata
from dataclasses import dataclass

from documents.reading import decode
from tasks.fields import LABELS
from tasks.list_views import STARTS_FORMULA
from tasks.services import Refused
from workshop.says import english, say

MOST_BYTES = 10 * 1024 * 1024
MOST_LINES = 5000
MOST_COLUMNS = 200
SEPARATORS = ";,\t"

csv.field_size_limit(MOST_BYTES)


@dataclass
class Line:
    number: int  # of its first line in the file, counted from 1
    cells: list


def text_of(upload):
    if upload.size > MOST_BYTES:
        raise Refused(("file", say("The file is too large: at most 10 MB, please.")))
    text = decode(upload.read()).replace("\0", "")
    if not text.strip():
        raise Refused(("file", say("The file is empty.")))
    return text


def read(text):
    """Returns the headings and the lines, without empty ones."""
    skipped, separator = 0, None
    if match := re.match(r'"?sep=(.)"?[ ]*(\r\n|\r|\n)', text):  # Excel writes and wants this
        separator, skipped, text = match[1], 1, text[match.end() :]
    separator = separator or _separator(text)
    lines = list(_lines(text, separator, skipped))
    if not lines:
        raise Refused(("file", say("The file is empty.")))
    first, lines = lines[0], lines[1:]
    if len(first.cells) > MOST_COLUMNS:
        raise Refused(
            (
                "file",
                say(
                    "The file has too many columns: at most {MOST_COLUMNS}, please.",
                    MOST_COLUMNS=MOST_COLUMNS,
                ),
            )
        )
    if not lines:
        raise Refused(("file", say("There is nothing below the headings in this file.")))
    if len(lines) > MOST_LINES:
        raise Refused(
            (
                "file",
                say(
                    "The file has too many lines: at most {MOST_LINES} tasks, please.",
                    MOST_LINES=MOST_LINES,
                ),
            )
        )
    return [cell.strip() for cell in first.cells], lines


def _lines(text, separator, skipped=0):
    # Without strict, a quote that is never closed would swallow the rest of the file.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True)
    begin = 1
    while True:
        try:
            cells = next(reader)
        except StopIteration:
            return
        except csv.Error as why:
            raise Refused(
                (
                    "file",
                    say(
                        "Line {begin}: the quotes in it aren't right, so it can't be read ({why}).",
                        begin=begin + skipped,
                        why=why,
                    ),
                )
            ) from None
        if any(cell.strip() for cell in cells):
            yield Line(begin + skipped, [_plain(cell) for cell in cells])
        begin = reader.line_num + 1


def _separator(text):
    """The one with which the headings have the most parts"""

    def columns(separator):
        try:
            return len(next(_lines(text, separator)).cells)
        except (Refused, StopIteration):
            return 0

    return max(SEPARATORS, key=columns)


def _plain(cell):
    """Our own CSV files have a ' before what a spreadsheet would take for a formula."""
    cell = cell.replace("\r\n", "\n").replace("\r", "\n")
    if cell.startswith("'") and cell[1:].lstrip(" ").startswith(STARTS_FORMULA):
        return cell[1:]
    return cell


# Which column is which field

FIELDS = [
    "number", "title", "description", "type", "status", "priority", "assignee",
    "start", "due", "estimate", "percent", "parent", "reference",
]  # fmt: skip

# Other headings that are often used, also in German
SYNONYMS = {
    "number": "no nr task tasknumber taskno nummer aufgabennummer",
    "title": "name summary subject taskname tasktitle titel aufgabe betreff bezeichnung",
    "description": "text details notes note body beschreibung notiz notizen bemerkung",
    "type": "kind tasktype typ art",
    "status": "state zustand stand",
    "priority": "prio prioritat wichtigkeit",
    "assignee": "assigned assignedto person responsible owner email worker who "
    "zustandig verantwortlich bearbeiter mitarbeiter zugewiesen zugewiesenan",
    "start": "startdate begin from firstday beginn anfang von starttermin erstertag startdatum",
    "due": "duedate end enddate deadline finish until lastday to "
    "ende fallig bis termin frist letztertag falligam enddatum",
    "estimate": "hours estimated estimatehours estimatedhours effort stunden aufwand schatzung",
    "percent": "done progress percentdone percentcomplete complete prozent fortschritt erledigt",
    "parent": "parenttask parentreference parentref parentid parentnumber above partof "
    "ubergeordnet obergruppe elternaufgabe teilvon ubergeordneteaufgabe",
    "reference": "ref id key ticket code externalid externalreference referenz referenznummer kennung",
}


def _bare(text):
    """Only the letters and digits, without accents, small"""
    text = unicodedata.normalize("NFKD", text).casefold().replace("ß", "ss")
    return "".join(sign for sign in text if sign.isalnum())


def guess(headings, own_fields):
    """For each heading the name of a field or an empty text. own_fields: {value: name}. Nothing is
    guessed twice; what is written exactly like the field comes first."""
    exact, own, labels, others = {}, {}, {}, {}
    for name in FIELDS:
        exact[_bare(name)] = name
        labels.setdefault(_bare(str(LABELS.get(name, say("No.")))), name)
        with english():
            labels.setdefault(_bare(str(LABELS.get(name, "No."))), name)
        for word in SYNONYMS[name].split():
            others.setdefault(word, name)
    for value, name in own_fields.items():
        own.setdefault(_bare(name), value)
    found, used = [""] * len(headings), set()
    for names in (exact, own, labels, others):
        for i, heading in enumerate(headings):
            name = names.get(_bare(heading))
            if name and not found[i] and name not in used:
                found[i] = name
                used.add(name)
    return found
