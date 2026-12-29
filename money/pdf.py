"""The invoice as a PDF file. It has the same as the page templates/money/invoice.html."""

from pathlib import Path

from fpdf import FPDF
from fpdf.enums import TableBordersLayout
from fpdf.fonts import FontFace

from workshop.says import say

FONTS = Path(__file__).parent / "fonts"  # DejaVu, for the letters of nearly all of Europe
LINE = 6  # millimetres
SUM_WIDTH = 38


class Paper(FPDF):
    def __init__(self, title):
        super().__init__(format="A4")
        self.title_text = title
        self.set_margins(22, 20)
        self.set_auto_page_break(True, margin=24)
        self.add_font("DejaVu", "", FONTS / "DejaVuSans.ttf")
        self.add_font("DejaVu", "B", FONTS / "DejaVuSans-Bold.ttf")
        self.set_title(title)

    def footer(self):
        self.set_y(-16)
        self.set_font("DejaVu", "", 8)
        self.cell(
            0,
            5,
            say(
                "{title_text}, page {page_no} of {{nb}}",
                title_text=self.title_text,
                page_no=self.page_no(),
            ),
        )

    def paragraph(self, text, size=10, style="", height=LINE):
        self.set_font("DejaVu", style, size)
        self.multi_cell(0, height, text, align="L", new_x="LMARGIN", new_y="NEXT")


def title_of(invoice):
    if invoice.cancels:
        return say("Cancellation {number}", number=invoice.number)
    return say("Invoice {number}", number=invoice.number)


def pdf_of(invoice):
    paper = Paper(title_of(invoice))
    paper.set_creation_date(invoice.issued_at)
    paper.add_page()
    if invoice.client_address:
        paper.paragraph(invoice.client_address)
        paper.ln(12)
    paper.paragraph(title_of(invoice), 18, "B", 9)
    paper.ln(3)
    if invoice.cancels:
        paper.paragraph(
            say(
                "This cancels the invoice {number} of {date}.",
                number=invoice.cancels.number,
                date=invoice.cancels.date,
            )
        )
    paper.paragraph(say("Date: {date}", date=invoice.date))
    paper.paragraph(say("Project: {project_name}", project_name=invoice.project_name))
    paper.paragraph(say("Period: {first} to {last}", first=invoice.first, last=invoice.last))
    paper.ln(6)
    _lines(paper, invoice)
    _sums(paper, invoice)
    return bytes(paper.output())


def _lines(paper, invoice):
    paper.set_font("DejaVu", "", 10)
    paper.set_draw_color(190)
    with paper.table(
        col_widths=(paper.epw - SUM_WIDTH, SUM_WIDTH),
        text_align=("LEFT", "RIGHT"),
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        headings_style=FontFace(emphasis="BOLD"),
        line_height=LINE,
        padding=(1, 1),
    ) as table:
        table.row((say("What"), say("Euros")))
        for line in invoice.lines.all():
            table.row((line.text, line.sum))


def _sums(paper, invoice):
    rows = [
        (say("Net"), invoice.net, ""),
        (say("Tax {tax_text} %", tax_text=invoice.tax_text), invoice.tax_sum, ""),
        (say("Total"), invoice.total, "B"),
    ]
    if paper.will_page_break(3 + len(rows) * 7):  # they stay together
        paper.add_page()
    paper.ln(3)
    for label, amount, style in rows:
        paper.set_font("DejaVu", style, 10)
        paper.cell(paper.epw - SUM_WIDTH, 7, label, align="R")
        paper.cell(SUM_WIDTH, 7, amount, align="R", new_x="LMARGIN", new_y="NEXT")
