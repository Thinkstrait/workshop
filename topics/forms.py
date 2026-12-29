from tasks.forms import MARKDOWN
from workshop.forms import BaseForm, LongTextField, text_field
from workshop.says import later

LONGEST = 50_000


def _text(label, missing, rows):
    return LongTextField(
        label=label,
        rows=rows,
        max_length=LONGEST,
        help_text=MARKDOWN,
        error_messages={
            "required": missing,
            "max_length": later(
                "{label}: at most {LONGEST} characters, please.", label=label, LONGEST=LONGEST
            ),
        },
    )


class TopicForm(BaseForm):
    title = text_field(later("Title"), later("A topic needs a title."))
    text = _text(later("Text"), later("Write what it is about."), 5)


class ReplyForm(BaseForm):
    reply = _text(later("Reply"), later("Write something first."), 4)
