"""Onde o trecho usado na resposta está na página do PDF (AKA-71).

O visualizador mostra cada página como imagem (services/visualizacao.py). Para
destacar o trecho, procuramos cada linha do texto do trecho na página e
devolvemos retângulos em fração da largura e da altura da página (0 a 1). O
front desenha esses retângulos por cima da imagem, em qualquer zoom.
"""

import re
from pathlib import Path

import pymupdf

# Linhas menores que isso (número de item, "Nota:", cabeçalho curto) aparecem
# em vários pontos da página e marcariam texto fora do trecho.
MIN_LINE_LENGTH = 10


def excerpt_lines(text):
    """Linhas do trecho prontas para a busca: espaços normalizados, sem linhas
    curtas e sem repetição, na ordem em que aparecem no texto."""
    lines = []
    for raw_line in (text or "").splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if len(line) >= MIN_LINE_LENGTH and line not in lines:
            lines.append(line)
    return lines


def excerpt_rectangles(page, text):
    """Retângulos das linhas do trecho encontradas em `page` (pymupdf.Page),
    em fração do tamanho da página."""
    width, height = page.rect.width, page.rect.height
    rectangles = []
    for line in excerpt_lines(text):
        for found in page.search_for(line):
            rectangles.append(
                {
                    "x0": round(found.x0 / width, 4),
                    "y0": round(found.y0 / height, 4),
                    "x1": round(found.x1 / width, 4),
                    "y1": round(found.y1 / height, 4),
                }
            )
    return rectangles


def excerpt_rectangles_in_pdf(pdf_path: Path, page_number, text):
    """Retângulos do trecho na página `page_number` (começa em 1) do PDF."""
    with pymupdf.open(pdf_path) as pdf:
        return excerpt_rectangles(pdf[page_number - 1], text)
