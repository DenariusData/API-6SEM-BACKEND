"""
AKA-67: a rota de perguntas identifica o idioma da pergunta quando o campo
"idioma" vem como "auto". Um teste por caso de teste do card (CT-01 a CT-05).
"""

import json
import uuid
from unittest.mock import patch

from django.test import Client, TestCase

from core_api.models import RegistroPergunta
from core_api.utils.jwt_auth import generate_token

USER = {
    "id": str(uuid.uuid4()),
    "email": "engenharia@akaer.com.br",
    "role_code": "ENGENHARIA",
}

ENGLISH_EXCERPT = "The Constellation Architecture shall ..."
ENGLISH_TITLE = "CxP 70000 (REV. B), CONSTELLATION ARCHITECTURE REQUIREMENTS"
EXCERPTS = [
    {
        "documento": "NASA/CxP_70000_RevB.031898.pdf",
        "titulo": ENGLISH_TITLE,
        "url_pdf": "https://everyspec.com/CxP_70000_RevB.pdf",
        "pagina_inicio": 42,
        "pagina_fim": 43,
        "texto": ENGLISH_EXCERPT,
        "similaridade": 0.62,
    },
]

SEARCH = "core_api.services.rag.pergunta.buscar_trechos"
ASK_AI = "core_api.services.rag.pergunta.perguntar_ia"


@patch(ASK_AI, return_value="A arquitetura deve ... [1]")
@patch(SEARCH, return_value=EXCERPTS)
class QuestionLanguageTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.headers = {"HTTP_AUTHORIZATION": f"Bearer {generate_token(USER)}"}

    def _ask(self, question, language):
        return self.client.post(
            "/api/perguntas/",
            data=json.dumps({"pergunta": question, "idioma": language}),
            content_type="application/json",
            **self.headers,
        )

    def _assert_answered_in(self, response, language, mock_ai):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["idioma"], language)
        self.assertEqual(mock_ai.call_args.kwargs.get("idioma"), language)
        self.assertEqual(RegistroPergunta.objects.get().idioma, language)

    def test_question_in_english_is_answered_in_english(self, mock_search, mock_ai):
        """CT-01"""
        response = self._ask("What are the architecture requirements?", "auto")

        self._assert_answered_in(response, "en", mock_ai)

    def test_question_in_portuguese_is_answered_in_portuguese(
        self, mock_search, mock_ai
    ):
        """CT-02"""
        response = self._ask("Quais são os requisitos de arquitetura?", "auto")

        self._assert_answered_in(response, "pt-BR", mock_ai)

    def test_question_with_no_language_clue_uses_the_default_language(
        self, mock_search, mock_ai
    ):
        """CT-03"""
        response = self._ask("FED-STD-123H", "auto")

        self._assert_answered_in(response, "pt-BR", mock_ai)

    def test_cited_excerpt_stays_in_the_original_language(self, mock_search, mock_ai):
        """CT-04"""
        response = self._ask("Quais são os requisitos de arquitetura?", "auto")

        data = response.json()
        self.assertEqual(data["idioma"], "pt-BR")
        self.assertEqual(data["trechos_extraidos"][0]["texto"], ENGLISH_EXCERPT)
        self.assertEqual(data["fontes"][0]["titulo"], ENGLISH_TITLE)

    def test_language_chosen_by_the_user_wins_over_the_question_language(
        self, mock_search, mock_ai
    ):
        """CT-05"""
        response = self._ask("What are the architecture requirements?", "pt-BR")

        self._assert_answered_in(response, "pt-BR", mock_ai)
