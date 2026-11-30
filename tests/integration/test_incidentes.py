"""Confirmação de incidente e aviso aos titulares (AKA-113).

    GET  /api/incidentes/
    POST /api/incidentes/

Os e-mails vão para o backend em memória do Django (locmem): o que seria
enviado fica em `mail.outbox`.
"""

import json
import uuid
from datetime import date, datetime
from datetime import timezone as dt_timezone
from unittest import mock

from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core_api.models import (
    AcaoAuditoria,
    EntidadeAuditoria,
    IncidenteSeguranca,
    LogAuditoria,
)
from core_api.services import alertas, incidentes
from core_api.services.auditoria import registrar_acao
from core_api.services.auth.autenticacao import AuthService
from core_api.utils.jwt_auth import generate_token
from credenciais.models import Papel, Usuario

URL = "/api/incidentes/"


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class IncidenteBase(TestCase):
    databases = {"default", "credenciais_db"}

    @classmethod
    def setUpTestData(cls):
        cls.admin = cls.usuario("admin@akaer.com.br", Papel.ADMINISTRADOR)
        cls.eng = cls.usuario("eng@akaer.com.br", Papel.ENGENHARIA)
        cls.qual = cls.usuario("qual@akaer.com.br", Papel.QUALIDADE)

    @staticmethod
    def usuario(email, papel):
        return AuthService.create_user(
            {"email": email, "password": "x12345", "name": email, "role": papel}
        )

    def setUp(self):
        self.client = Client()
        mail.outbox = []

    def auth(self, usuario=None):
        token = generate_token(usuario or self.admin)
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def corpo(self, **extra):
        dados = {
            "descricao": "Acesso indevido ao banco de credenciais.",
            "dados_afetados": "Nome e e-mail.",
            "medidas": "Senhas redefinidas e acesso bloqueado.",
            "contato": "privacidade@akaer.com.br",
            "abrangencia": "TODOS",
        }
        dados.update(extra)
        return dados

    def confirmar(self, usuario=None, **extra):
        return self.client.post(
            URL,
            data=json.dumps(self.corpo(**extra)),
            content_type="application/json",
            **self.auth(usuario),
        )

    def alerta(self):
        alertas.enviar_alerta(alertas.LOGIN_BLOQUEADO, self.eng["id"])
        mail.outbox = []
        return LogAuditoria.objects.filter(acao=AcaoAuditoria.ALERTA_SEGURANCA).last()


class ConfirmarIncidenteTests(IncidenteBase):
    def test_avisa_cada_titular_em_um_email_individual(self):
        resposta = self.confirmar()

        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertEqual(
            sorted(m.to for m in mail.outbox),
            [["admin@akaer.com.br"], ["eng@akaer.com.br"], ["qual@akaer.com.br"]],
        )
        for email in mail.outbox:
            self.assertEqual(email.cc, [])
            self.assertEqual(email.bcc, [])
            self.assertIn("incidente de segurança", email.subject)
            self.assertIn("Acesso indevido ao banco de credenciais.", email.body)
            self.assertIn("Nome e e-mail.", email.body)
            self.assertIn("privacidade@akaer.com.br", email.body)
        self.assertEqual(resposta.json()["incidente"]["titulares_notificados"], 3)

    def test_selecionados_avisa_so_os_escolhidos(self):
        resposta = self.confirmar(abrangencia="SELECIONADOS", usuarios=[self.eng["id"]])

        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertEqual([m.to for m in mail.outbox], [["eng@akaer.com.br"]])
        incidente = IncidenteSeguranca.objects.get()
        self.assertEqual(incidente.usuarios_notificados, [self.eng["id"]])

    def test_usuario_excluido_fica_de_fora_sem_erro(self):
        excluido = uuid.uuid4()  # id sem linha em credenciais_db

        resposta = self.confirmar(
            abrangencia="SELECIONADOS", usuarios=[self.eng["id"], str(excluido)]
        )

        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertEqual([m.to for m in mail.outbox], [["eng@akaer.com.br"]])

    def test_usuario_inativo_nao_recebe(self):
        Usuario.objects.using("credenciais_db").filter(id=self.qual["id"]).update(
            ativo=False
        )

        self.confirmar()

        self.assertNotIn(["qual@akaer.com.br"], [m.to for m in mail.outbox])

    def test_registra_incidente_e_notificacao_no_log(self):
        resposta = self.confirmar()
        incidente_id = str(resposta.json()["incidente"]["id"])

        acoes = list(
            LogAuditoria.objects.filter(
                entidade=EntidadeAuditoria.INCIDENTE, registro_id=incidente_id
            ).values_list("acao", "usuario_id")
        )

        admin_id = uuid.UUID(self.admin["id"])
        self.assertEqual(
            acoes,
            [
                (AcaoAuditoria.INCIDENTE_CONFIRMADO, admin_id),
                (AcaoAuditoria.TITULARES_NOTIFICADOS, admin_id),
            ],
        )

    def test_confirma_a_partir_do_alerta_uma_vez_so(self):
        alerta = self.alerta()

        primeira = self.confirmar(alerta_id=alerta.id)
        segunda = self.confirmar(alerta_id=alerta.id)

        self.assertEqual(primeira.status_code, 201, primeira.content)
        self.assertEqual(primeira.json()["incidente"]["alerta_id"], alerta.id)
        self.assertEqual(segunda.status_code, 409)
        self.assertEqual(segunda.json()["field"], "alerta_id")

    def test_alerta_inexistente_ou_de_outra_acao_e_recusado(self):
        outra = registrar_acao(
            self.admin["id"], AcaoAuditoria.LOGIN, EntidadeAuditoria.USUARIO
        )

        for alerta_id in (999999, outra.id, "12", True):
            with self.subTest(alerta_id=alerta_id):
                resposta = self.confirmar(alerta_id=alerta_id)
                self.assertEqual(resposta.status_code, 400)
                self.assertEqual(resposta.json()["field"], "alerta_id")
        self.assertEqual(mail.outbox, [])

    def test_devolve_o_prazo_de_3_dias_uteis_da_anpd(self):
        # Quinta-feira, 26/11/2026, 10h em Brasília: prazo na terça, 01/12.
        quinta = timezone.make_aware(datetime(2026, 11, 26, 10, 0))
        with mock.patch("django.utils.timezone.now", return_value=quinta):
            resposta = self.confirmar()

        self.assertEqual(resposta.json()["incidente"]["prazo_anpd"], "2026-12-01")

    def test_horario_do_email_e_o_de_brasilia(self):
        # 13h UTC = 10h em Brasília.
        instante = datetime(2026, 11, 26, 13, 0, tzinfo=dt_timezone.utc)
        with mock.patch("django.utils.timezone.now", return_value=instante):
            self.confirmar()

        self.assertIn("26/11/2026 às 10:00", mail.outbox[0].body)

    def test_recomendacao_padrao_quando_nao_informada(self):
        self.confirmar()

        self.assertIn("Troque a sua senha", mail.outbox[0].body)

    def test_campos_obrigatorios(self):
        casos = {
            "descricao": "",
            "dados_afetados": "   ",
            "medidas": None,
            "contato": "",
            "abrangencia": "ALGUNS",
        }
        for campo, valor in casos.items():
            with self.subTest(campo=campo):
                resposta = self.confirmar(**{campo: valor})
                self.assertEqual(resposta.status_code, 400)
                self.assertEqual(resposta.json()["field"], campo)

        resposta = self.confirmar(abrangencia="SELECIONADOS", usuarios=[])
        self.assertEqual(resposta.json()["field"], "usuarios")
        resposta = self.confirmar(abrangencia="SELECIONADOS", usuarios=["nao-e-uuid"])
        self.assertEqual(resposta.json()["field"], "usuarios")
        self.assertEqual(IncidenteSeguranca.objects.count(), 0)
        self.assertEqual(mail.outbox, [])

    def test_so_administrador_confirma_e_lista(self):
        self.assertEqual(self.confirmar(self.eng).status_code, 403)
        self.assertEqual(self.client.get(URL, **self.auth(self.eng)).status_code, 403)
        self.assertEqual(Client().get(URL).status_code, 401)
        self.assertEqual(mail.outbox, [])

    def test_lista_os_incidentes_confirmados(self):
        self.confirmar(descricao="Primeiro")
        self.confirmar(descricao="Segundo")

        lista = self.client.get(URL, **self.auth()).json()["incidentes"]

        self.assertEqual([i["descricao"] for i in lista], ["Segundo", "Primeiro"])
        self.assertEqual(lista[0]["confirmado_por_id"], self.admin["id"])
        self.assertNotIn("@akaer", json.dumps([i["confirmado_por_id"] for i in lista]))

    def test_incidente_nao_pode_ser_alterado(self):
        self.confirmar()
        incidente = IncidenteSeguranca.objects.get()
        incidente.descricao = "Outra coisa"

        with self.assertRaises(ValueError):
            incidente.save()

    def test_falha_no_envio_nao_perde_o_registro(self):
        with mock.patch(
            "core_api.services.incidentes.send_mass_mail", side_effect=OSError("smtp")
        ):
            resposta = self.confirmar()

        self.assertEqual(resposta.status_code, 201)
        self.assertEqual(IncidenteSeguranca.objects.count(), 1)


class PrazoAnpdTests(TestCase):
    def test_soma_dias_uteis_pulando_fim_de_semana(self):
        casos = {
            date(2026, 11, 23): date(2026, 11, 26),  # segunda -> quinta
            date(2026, 11, 26): date(2026, 12, 1),  # quinta -> terça
            date(2026, 11, 28): date(2026, 12, 2),  # sábado -> quarta
        }
        for inicio, esperado in casos.items():
            with self.subTest(inicio=inicio):
                self.assertEqual(incidentes.somar_dias_uteis(inicio, 3), esperado)
