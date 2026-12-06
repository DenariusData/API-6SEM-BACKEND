"""
Identifica o idioma da pergunta (AKA-67), para a IA responder no mesmo idioma.

Sem biblioteca externa: conta as palavras muito comuns de cada idioma e os
acentos do português. Em caso de empate ou de pergunta sem pista nenhuma,
devolve o idioma padrão.
"""

import re

PORTUGUESE = "pt-BR"
ENGLISH = "en"

PORTUGUESE_WORDS = frozenset(
    "a o as os um uma de do da dos das em no na nos nas para por com que qual "
    "quais como quando onde quem e ou se nao sao esta deve pode entre sobre".split()
)
ENGLISH_WORDS = frozenset(
    "the a an of in on at for to with what which how when where who and or if "
    "not is are does do must can should between about this that".split()
)
PORTUGUESE_ACCENTS = re.compile(r"[ãõáéíóúâêôàç]")
WORD = re.compile(r"[a-zãõáéíóúâêôàç]+")
# "a" existe nos dois idiomas e não ajuda a decidir.
SHARED_WORDS = PORTUGUESE_WORDS & ENGLISH_WORDS


def language_scores(question):
    """Pontos de cada idioma: uma palavra comum vale 1, um acento vale 2."""
    text = (question or "").lower()
    scores = {PORTUGUESE: 0, ENGLISH: 0}
    for word in WORD.findall(text):
        if word in SHARED_WORDS:
            continue
        if word in PORTUGUESE_WORDS:
            scores[PORTUGUESE] += 1
        elif word in ENGLISH_WORDS:
            scores[ENGLISH] += 1
    scores[PORTUGUESE] += 2 * len(PORTUGUESE_ACCENTS.findall(text))
    return scores


def detect_question_language(question, default=PORTUGUESE):
    """Devolve "pt-BR" ou "en"; o padrão quando a pergunta não dá pista."""
    if default not in (PORTUGUESE, ENGLISH):
        raise ValueError(f"Unsupported default language: {default}")
    scores = language_scores(question)
    if scores[PORTUGUESE] == scores[ENGLISH]:
        return default
    if scores[PORTUGUESE] > scores[ENGLISH]:
        return PORTUGUESE
    return ENGLISH
