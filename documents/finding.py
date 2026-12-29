"""Searching in the documents of a project."""

from django.db.models import Q, Value
from django.db.models.functions import StrIndex

from workshop.search import fold, split_words, words_in

from .models import Content, Version


def found_on(shelf, text):
    """Every word is in the title, the description, the name of the file or in the text of it.
    Of the versions only the newest one counts that the person may see."""
    documents = shelf.documents()
    versions = Version.objects.filter(document__project=shelf.project)
    contents = Content.objects.filter(version__document__project=shelf.project)
    for word in split_words(text):
        inside = contents.annotate(place=StrIndex("text", Value(fold(word)))).filter(place__gt=0)
        documents = documents.filter(
            words_in(word, "title", "description")
            | Q(shown_pk__in=versions.filter(words_in(word, "name")).order_by().values("pk"))
            | Q(shown_pk__in=inside.values("version"))
        )
    return shelf.rows(documents)
