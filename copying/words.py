"""Words in curly brackets, like {building}: whoever makes something from a template is asked for
each of them once, and what they answer stands everywhere instead."""

import re

# Not {{page}}: that is how a page of the wiki stands inside another one.
WORD = re.compile(r"(?<!\{)\{[ \t]*(\w[^{}\n]{0,99}?)[ \t]*\}(?!\})")


def words_in(texts):
    """In the order in which they come, each one once"""
    return list(dict.fromkeys(match[1] for text in texts for match in WORD.finditer(text or "")))


def put_in(answers):
    """A function that replaces the words in a text. answers: {word: what to write instead}"""
    if not answers:
        return lambda text: text
    # In one go: what somebody answers can have such brackets in it.
    return lambda text: WORD.sub(lambda match: answers.get(match[1], match[0]), text)
