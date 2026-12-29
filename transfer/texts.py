"""In the texts of a project, #12 is a link to a task. In the new project that task has another
number, so the text gets that one. Only what the application takes for a link is changed: a #12 in
code, or in the middle of a word, means something else and stays."""

import re

from wiki.text import LONGEST, read

_NUMBER = re.compile(r"#([1-9][0-9]{0,17})(?!\w)")
# Links that somebody has typed as an address: [the plan](/d/12)
_ADDRESS = re.compile(r"(\]\(\s*<?)/(t|d)/([0-9]{1,18})(?=[\s)>#?/])")
_PROJECT = re.compile(r"(\]\(\s*<?/p/)([A-Za-z][A-Za-z0-9]*)(?=[\s)>#?/])")
_FIRST = 10**17  # no task has such a number


class Texts:
    def __init__(self, tasks, documents, old_key, new_key):
        """tasks, documents: {number until now: new number}"""
        self.tasks, self.documents = tasks, documents
        self.old_key, self.new_key = old_key, new_key

    def of(self, text):
        if "#" in text:
            text = self._with_numbers(text)
        if "](" in text:
            text = _ADDRESS.sub(self._address, text)
            text = _PROJECT.sub(self._project, text)
        return text

    def _with_numbers(self, text):
        """What is a link is decided by whoever shows it. So every number is replaced by one that says
        only which of them it is, and then those are looked for that have become links."""
        found = list(_NUMBER.finditer(text))
        if not found or len(text) > LONGEST:
            return text
        counts = iter(range(_FIRST, _FIRST + len(found)))
        marked = _NUMBER.sub(lambda match: f"#{next(counts)}", text)
        links = {number - _FIRST for number in _task_numbers(read(marked)) if number >= _FIRST}
        parts, done = [], 0
        for i, match in enumerate(found):
            if i in links:
                new = self.tasks.get(int(match[1]))
                # One that isn't in the project must not lead to some other task here.
                parts += [text[done : match.start()], f"#{new}" if new else f"\\#{match[1]}"]
                done = match.end()
        return "".join(parts) + text[done:]

    def _address(self, match):
        numbers = self.tasks if match[2] == "t" else self.documents
        new = numbers.get(int(match[3]))
        return f"{match[1]}/{match[2]}/{new}" if new else match[0]

    def _project(self, match):
        same = match[2].upper() == self.old_key
        return f"{match[1]}{self.new_key}" if same else match[0]


def _task_numbers(tokens):
    for token in tokens:
        if token.type == "task":
            yield token.meta["number"]
        if token.children:
            yield from _task_numbers(token.children)
