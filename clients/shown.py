"""Texts as clients read them, and the texts of clients as we read them."""

from django.utils.html import format_html

from wiki.shown import Showing


def as_typed(text):
    """What somebody from outside has written is shown as it was typed: no pictures from other places
    that would tell them who reads it, and no links that look like ours."""
    return format_html('<div class="text">{}</div>', text)


class _NoWiki:
    def find(self, titles):
        return {}


class ForClients(Showing):
    """Links to our tasks and to the wiki are only their words, whether there is something or not."""

    def __init__(self):
        super().__init__(_NoWiki(), headings_from=3)

    def look_up_tasks(self, *sources):
        pass

    def link(self, found):
        return format_html("{}", found.shown)

    def comment(self, comment):
        return self.text(comment.text) if comment.author.is_ours else as_typed(comment.text)
