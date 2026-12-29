from unicodedata import category

from django import forms

from workshop.forms import BaseForm, LongTextField, text_field, version_field
from workshop.says import later, listed, say

from .models import TITLE_LENGTH
from .text import LONGEST, NOT_IN_TITLES, clean_title
from .tree import in_order


class UnderField(forms.Field):
    """Chosen and sent by its title. The old name of a page is understood as well."""

    widget = forms.Select

    def offer(self, wiki, page):
        self.wiki = wiki
        pages = list(wiki.pages().defer("text"))
        within = {one.pk for one, _ in in_order(pages, page)} if page else ()
        titles = sorted((one for one in pages if one.pk not in within), key=lambda one: one.key)
        self.widget.choices = [
            ("", say("— under no other page —")),
            *((one.title, one.title) for one in titles),
        ]

    def clean(self, value):
        if not (value or "").strip():
            return None
        page = self.wiki.named(value)
        if page is None:
            raise forms.ValidationError(
                say("The page “{value}” doesn't exist any more. Choose another.", value=value)
            )
        return page


class PageForm(BaseForm):
    title = text_field(later("Title"), later("A page needs a title."), max_length=TITLE_LENGTH)
    text = LongTextField(
        label=later("Text"),
        required=False,
        strip=False,  # empty spaces at the beginning of a line mean something
        rows=22,
        max_length=LONGEST,
        error_messages={
            "max_length": later(
                "The text is too long: at most {LONGEST} characters. Divide it into several pages.",
                LONGEST=LONGEST,
            )
        },
    )
    under = UnderField(label=later("Lies under"), required=False)
    note = text_field(
        later("Note"),
        help_text=later(
            "What you have changed, in a few words. It stands in the list of versions."
        ),
    )
    version = version_field()

    def __init__(self, data=None, *, wiki, page=None, **kwargs):
        super().__init__(data, **kwargs)
        self.page = page
        self.fields["under"].offer(wiki, page)

    def clean_title(self):
        title = clean_title(self.cleaned_data["title"])
        if any(char in NOT_IN_TITLES for char in title):
            raise forms.ValidationError(
                say(
                    "A title can't have any of these characters: {NOT_IN_TITLES}",
                    NOT_IN_TITLES=listed(NOT_IN_TITLES, " "),
                )
            )
        # Browsers understand these in an address as "one level up", and never ask for the page.
        parts = set(title.replace("\\", "/").split("/"))
        if parts & {".", ".."} or any(category(char) == "Cc" for char in title):
            raise forms.ValidationError(say("A page can't have this title."))
        return title

    def clean(self):
        values = super().clean()
        if self.page and "under" not in self.data:  # not sent is not the same as empty
            values["under"] = self.page.parent
        return values


class CompareForm(forms.Form):
    first = forms.IntegerField()
    second = forms.IntegerField()
