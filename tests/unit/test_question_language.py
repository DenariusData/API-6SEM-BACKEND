import pytest

from core_api.services.rag.question_language import (
    ENGLISH,
    PORTUGUESE,
    detect_question_language,
    language_scores,
)


@pytest.mark.parametrize(
    "question",
    [
        "Quais são os requisitos de arquitetura?",
        "Como marcar a carga para o embarque?",
        "Qual o torque do parafuso",
        "Inspeção visual",
    ],
)
def test_question_in_portuguese_is_detected_as_portuguese(question):
    assert detect_question_language(question, default=ENGLISH) == PORTUGUESE


@pytest.mark.parametrize(
    "question",
    [
        "What are the architecture requirements?",
        "How should the cargo be marked for shipment?",
        "Which torque must the bolt have",
    ],
)
def test_question_in_english_is_detected_as_english(question):
    assert detect_question_language(question, default=PORTUGUESE) == ENGLISH


@pytest.mark.parametrize("question", ["FED-STD-123H", "ISO 9001", "", "   ", None])
@pytest.mark.parametrize("default", [PORTUGUESE, ENGLISH])
def test_question_with_no_clue_gets_the_default_language(question, default):
    assert detect_question_language(question, default=default) == default


def test_default_language_is_portuguese_when_not_informed():
    assert detect_question_language("MIL-HDBK-21") == PORTUGUESE


def test_tie_between_the_languages_gets_the_default():
    # "de" conta 1 para o português e "the" conta 1 para o inglês.
    question = "de the"

    assert language_scores(question) == {PORTUGUESE: 1, ENGLISH: 1}
    assert detect_question_language(question, default=ENGLISH) == ENGLISH
    assert detect_question_language(question, default=PORTUGUESE) == PORTUGUESE


def test_unsupported_default_language_is_refused():
    with pytest.raises(ValueError, match="Unsupported default language: es"):
        detect_question_language("Qual o torque?", default="es")


def test_common_word_counts_one_point_for_its_language():
    assert language_scores("requisitos de arquitetura") == {PORTUGUESE: 1, ENGLISH: 0}
    assert language_scores("requirements of architecture") == {
        PORTUGUESE: 0,
        ENGLISH: 1,
    }


def test_portuguese_accent_counts_two_points():
    assert language_scores("inspeção") == {PORTUGUESE: 4, ENGLISH: 0}


def test_word_that_exists_in_both_languages_counts_for_none():
    # "a" é artigo nos dois idiomas.
    assert language_scores("a") == {PORTUGUESE: 0, ENGLISH: 0}


def test_score_ignores_upper_case():
    assert language_scores("WHAT IS THE TORQUE") == {PORTUGUESE: 0, ENGLISH: 3}


def test_accent_outweighs_english_words_in_a_mixed_question():
    # 2 palavras do inglês contra 1 do português + 1 acento (2 pontos).
    question = "the torque of fixação de bolt"

    assert language_scores(question) == {PORTUGUESE: 5, ENGLISH: 2}
    assert detect_question_language(question) == PORTUGUESE
