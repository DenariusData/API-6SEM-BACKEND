"""Testes unitários do destaque do trecho no visualizador (AKA-71).

O PDF é criado em memória com PyMuPDF: sem arquivo, banco ou rede.
"""

from unittest.mock import patch

import pymupdf
import pytest

from core_api.services import excerpt_highlight
from core_api.services.excerpt_highlight import excerpt_lines, excerpt_rectangles

FIRST_LINE = "Marking shall be legible and durable"
SECOND_LINE = "on two opposite sides of the container"
UNRELATED_LINE = "Storage temperature must stay below 40 C"
PAGE_WIDTH, PAGE_HEIGHT = 600, 800


def _pdf_with_pages(*pages_text):
    pdf = pymupdf.open()
    for lines in pages_text:
        page = pdf.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        for i, line in enumerate(lines):
            page.insert_text((72, 100 + 20 * i), line)
    return pdf


@pytest.fixture
def page():
    pdf = _pdf_with_pages([FIRST_LINE, SECOND_LINE, UNRELATED_LINE])
    yield pdf[0]
    pdf.close()


def test_lines_have_spaces_collapsed_and_are_trimmed():
    text = "   Marking   shall be\tlegible and durable  \n"

    lines = excerpt_lines(text)

    assert lines == [FIRST_LINE]


def test_short_lines_are_skipped():
    text = f"3.2\nNote:\n{FIRST_LINE}"

    lines = excerpt_lines(text)

    assert lines == [FIRST_LINE]


def test_repeated_lines_are_searched_once():
    text = f"{FIRST_LINE}\n{SECOND_LINE}\n{FIRST_LINE}"

    lines = excerpt_lines(text)

    assert lines == [FIRST_LINE, SECOND_LINE]


@pytest.mark.parametrize("text", ["", None])
def test_empty_excerpt_has_no_lines(text):
    assert excerpt_lines(text) == []


def test_each_excerpt_line_found_on_the_page_gets_a_rectangle(page):
    text = f"{FIRST_LINE}\n{SECOND_LINE}"

    rectangles = excerpt_rectangles(page, text)

    assert len(rectangles) == 2
    assert rectangles[0]["y0"] < rectangles[1]["y0"]


def test_rectangles_are_fractions_of_the_page_size(page):
    expected = page.search_for(FIRST_LINE)[0]

    (rectangle,) = excerpt_rectangles(page, FIRST_LINE)

    assert rectangle == {
        "x0": round(expected.x0 / PAGE_WIDTH, 4),
        "y0": round(expected.y0 / PAGE_HEIGHT, 4),
        "x1": round(expected.x1 / PAGE_WIDTH, 4),
        "y1": round(expected.y1 / PAGE_HEIGHT, 4),
    }


def test_text_outside_the_excerpt_is_not_marked(page):
    unrelated_top = page.search_for(UNRELATED_LINE)[0].y0 / PAGE_HEIGHT

    rectangles = excerpt_rectangles(page, f"{FIRST_LINE}\n{SECOND_LINE}")

    assert all(r["y1"] < unrelated_top for r in rectangles)


def test_excerpt_that_is_not_on_the_page_has_no_rectangles(page):
    rectangles = excerpt_rectangles(page, "This sentence is not in the document")

    assert rectangles == []


@pytest.mark.parametrize("page_number, expected_count", [(1, 0), (2, 1)])
def test_page_number_starts_at_one(page_number, expected_count):
    pdf = _pdf_with_pages([UNRELATED_LINE], [FIRST_LINE])

    with patch.object(excerpt_highlight.pymupdf, "open", return_value=pdf):
        rectangles = excerpt_highlight.excerpt_rectangles_in_pdf(
            "doc.pdf", page_number, FIRST_LINE
        )

    assert len(rectangles) == expected_count
