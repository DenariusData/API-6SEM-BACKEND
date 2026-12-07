"""
AKA-68: a lista de idiomas da pergunta fica na configuração (.env), para
incluir outro idioma sem mexer no código.

Casos de teste de integração escritos pelo Tester no card AKA-68:
- CT-01: a rota devolve os idiomas da configuração
- CT-02: um idioma fora da configuração é recusado e nada é gravado
- CT-03: um idioma novo da configuração é aceito, respondido nele e gravado
"""

import json
import uuid
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from core_api.models import RegistroPergunta
from core_api.utils.jwt_auth import generate_token

USUARIO = {
    "id": str(uuid.uuid4()),
    "email": "engenharia@akaer.com.br",
    "role_code": "ENGENHARIA",
}

TRECHO = {
    "documento": "NASA/CxP_70000_RevB.031898.pdf",
    "titulo": "CxP 70000 (REV. B), CONSTELLATION ARCHITECTURE REQUIREMENTS",
    "url_pdf": "https://everyspec.com/CxP_70000_RevB.pdf",
    "pagina_inicio": 42,
    "pagina_fim": 43,
    "texto": "The Constellation Architecture shall ...",
    "similaridade": 0.62,
}

BUSCAR = "core_api.services.rag.pergunta.buscar_trechos"
OLLAMA = "core_api.services.rag.pergunta._ollama"


@override_settings(IDIOMAS_ACEITOS=["pt-BR", "en", "es"], IDIOMA_PADRAO="pt-BR")
class IdiomasEmConfiguracaoTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.headers = {"HTTP_AUTHORIZATION": f"Bearer {generate_token(USUARIO)}"}

    def perguntar(self, idioma):
        return self.client.post(
            "/api/perguntas/",
            data=json.dumps(
                {"pergunta": "¿Cuáles son los requisitos?", "idioma": idioma}
            ),
            content_type="application/json",
            **self.headers,
        )

    def test_ct01_rota_devolve_os_idiomas_da_configuracao(self):
        resposta = self.client.get("/api/perguntas/idiomas/", **self.headers)

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(
            resposta.json(), {"idiomas": ["pt-BR", "en", "es"], "padrao": "pt-BR"}
        )

    def test_ct01_rota_de_idiomas_exige_login(self):
        resposta = self.client.get("/api/perguntas/idiomas/")

        self.assertEqual(resposta.status_code, 401)

    def test_ct02_idioma_fora_da_configuracao_e_recusado_e_nada_e_gravado(self):
        resposta = self.perguntar("fr")

        self.assertEqual(resposta.status_code, 400)
        self.assertIn("pt-BR, en, es", resposta.json()["detail"])
        self.assertFalse(RegistroPergunta.objects.exists())

    @patch(OLLAMA, return_value={"message": {"content": "Los requisitos son ... [1]"}})
    @patch(BUSCAR, return_value=[TRECHO])
    def test_ct03_idioma_novo_da_configuracao_e_aceito_e_gravado(self, _buscar, ollama):
        resposta = self.perguntar("es")

        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual(resposta.json()["idioma"], "es")
        self.assertEqual(RegistroPergunta.objects.get().idioma, "es")
        chamadas_chat = [
            c.args[1]["messages"]
            for c in ollama.call_args_list
            if c.args[0] == "/api/chat"
        ]
        prompt_sistema = chamadas_chat[0][0]["content"]
        self.assertIn("language whose code is es", prompt_sistema)
