"""Versão só do documento e histórico do usuário (AKA-109).

Pedido: tirar o versionamento das cláusulas e ter somente as versões do termo
em si; o usuário vê o histórico dos documentos que respondeu (os antigos em
leitura); editar é publicar o documento inteiro de novo; cada cláusula mantém
o aceite e o flag de obrigatório ou opcional.
"""

import json
import uuid

from core_api.models import (
    AcaoAuditoria,
    AceiteTermo,
    DocumentoTermos,
    LogAuditoria,
    Termo,
)
from core_api.services import termos
from tests.integration.test_termos import sem_trava_de_prova
from tests.integration.test_termos_prova import ProvaBase


class VersaoBase(ProvaBase):
    def eng_id(self):
        return uuid.UUID(self.eng["id"])

    def vigentes(self):
        return [
            {
                "titulo": t.titulo,
                "texto": t.texto,
                "obrigatorio": t.obrigatorio,
                "validade_dias": t.validade_dias,
            }
            for t in Termo.objects.filter(ativo=True).order_by("id")
        ]

    def publicar(self, token, clausulas):
        return self.client.post(
            "/api/termos/documentos/",
            data=json.dumps({"clausulas": clausulas}),
            content_type="application/json",
            **self.auth(token),
        )

    def publicar_mudando(self, titulo, **mudancas):
        """Publica o documento igual ao atual, com uma cláusula alterada."""
        clausulas = self.vigentes()
        for c in clausulas:
            if c["titulo"] == titulo:
                c.update(mudancas)
        return self.publicar(self.token_admin(), clausulas)

    def historico(self, token):
        return self.client.get("/api/auth/termos/historico/", **self.auth(token))

    def titulo_obrigatorio(self):
        return self.obrigatorios()[0].titulo


class PublicarDocumentoTests(VersaoBase):
    def test_mudar_o_texto_de_uma_clausula_publica_uma_versao_nova_do_documento(self):
        antes = termos.documento_vigente()
        titulo = self.titulo_obrigatorio()

        resposta = self.publicar_mudando(titulo, texto="Texto reescrito")

        self.assertEqual(resposta.status_code, 201, resposta.content)
        novo = termos.documento_vigente()
        self.assertNotEqual(novo.pk, antes.pk)
        self.assertEqual(resposta.json()["documento"]["id"], novo.pk)
        self.assertEqual(resposta.json()["documento"]["numero"], 2)
        textos = {t.titulo: t.texto for t in novo.termos.all()}
        self.assertEqual(textos[titulo], "Texto reescrito")

    def test_clausula_que_nao_mudou_continua_a_mesma(self):
        titulo = self.titulo_obrigatorio()
        iguais = {
            t.titulo: t.id
            for t in Termo.objects.filter(ativo=True).exclude(titulo=titulo)
        }

        self.publicar_mudando(titulo, texto="Outro texto")

        em_vigor = {t.titulo: t.id for t in Termo.objects.filter(ativo=True)}
        for nome, id_ in iguais.items():
            self.assertEqual(em_vigor[nome], id_)
        self.assertEqual(Termo.objects.filter(ativo=True).count(), len(iguais) + 1)

    def test_a_clausula_antiga_fica_inativa_e_o_documento_antigo_nao_muda(self):
        antes = termos.documento_vigente()
        titulo = self.titulo_obrigatorio()
        texto_antigo = Termo.objects.get(ativo=True, titulo=titulo).texto

        self.publicar_mudando(titulo, texto="Outro texto")

        antigo = Termo.objects.get(titulo=titulo, texto=texto_antigo)
        self.assertFalse(antigo.ativo)
        self.assertIn(antigo.id, antes.termos.values_list("id", flat=True))

    def test_clausula_nova_entra_e_clausula_que_saiu_deixa_de_valer(self):
        clausulas = self.vigentes()
        saiu = clausulas.pop()
        clausulas.append(
            {
                "titulo": "Cookies",
                "texto": "Usamos cookies.",
                "obrigatorio": False,
                "validade_dias": 90,
            }
        )

        resposta = self.publicar(self.token_admin(), clausulas)

        self.assertEqual(resposta.status_code, 201, resposta.content)
        ativos = {t.titulo: t for t in Termo.objects.filter(ativo=True)}
        self.assertIn("Cookies", ativos)
        self.assertNotIn(saiu["titulo"], ativos)
        self.assertFalse(ativos["Cookies"].obrigatorio)
        self.assertEqual(ativos["Cookies"].validade_dias, 90)

    def test_cada_clausula_mantem_o_flag_de_obrigatorio_ou_opcional(self):
        titulo = self.titulo_obrigatorio()

        self.publicar_mudando(titulo, obrigatorio=False)

        self.assertFalse(Termo.objects.get(ativo=True, titulo=titulo).obrigatorio)
        self.assertEqual(Termo.objects.filter(ativo=True, obrigatorio=False).count(), 2)

    def test_publicar_sem_mudar_nada_e_recusado_e_nao_cria_versao(self):
        antes = DocumentoTermos.objects.count()
        ativos = Termo.objects.filter(ativo=True).count()

        resposta = self.publicar(self.token_admin(), self.vigentes())

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.json()["field"], "clausulas")
        self.assertEqual(DocumentoTermos.objects.count(), antes)
        self.assertEqual(Termo.objects.filter(ativo=True).count(), ativos)

    def test_a_versao_da_clausula_e_interna_e_nao_aparece_no_documento(self):
        titulo = self.titulo_obrigatorio()
        self.publicar_mudando(titulo, texto="Outro texto")

        termo = Termo.objects.get(ativo=True, titulo=titulo)
        self.assertEqual(termo.versao, "2")
        for documento in self.client.get(
            "/api/termos/documentos/", **self.auth(self.token_admin())
        ).json()["documentos"]:
            for clausula in documento["termos"]:
                self.assertNotIn("versao", clausula)

    def test_versoes_do_documento_sao_numeradas_em_sequencia(self):
        titulo = self.titulo_obrigatorio()
        self.publicar_mudando(titulo, texto="B")
        self.publicar_mudando(titulo, texto="C")

        resposta = self.client.get(
            "/api/termos/documentos/", **self.auth(self.token_admin())
        )

        self.assertEqual(
            [d["numero"] for d in resposta.json()["documentos"]], [3, 2, 1]
        )

    def test_todos_voltam_a_responder_o_documento_inteiro(self):
        token = self.login()["token"]
        self.usar(token)
        self.assertFalse(termos.tem_obrigatorio_pendente(self.eng_id()))

        self.publicar_mudando(self.titulo_obrigatorio(), texto="Texto novo")

        self.assertTrue(termos.tem_obrigatorio_pendente(self.eng_id()))
        self.assertEqual(
            len(termos.pendentes(self.eng_id())),
            Termo.objects.filter(ativo=True).count(),
        )

    def test_cadastro_antigo_sem_versao_recebe_a_versao_interna(self):
        resposta = self.client.post(
            "/api/termos/",
            data=json.dumps({"titulo": "Cookies", "texto": "Usamos cookies."}),
            content_type="application/json",
            **self.auth(self.token_admin()),
        )

        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertEqual(resposta.json()["termo"]["versao"], "2")

    def test_publicar_vai_para_o_log_de_auditoria(self):
        titulo = self.titulo_obrigatorio()

        self.publicar_mudando(titulo, texto="Outro texto")

        novo = Termo.objects.get(ativo=True, titulo=titulo)
        self.assertTrue(
            LogAuditoria.objects.filter(
                acao=AcaoAuditoria.CRIADO, registro_id=str(novo.id)
            ).exists()
        )

    def test_so_o_administrador_publica(self):
        token = self.login()["token"]

        resposta = self.publicar(token, self.vigentes())

        self.assertEqual(resposta.status_code, 403)

    def test_dados_invalidos_sao_recusados(self):
        base = self.vigentes()
        casos = {
            "lista vazia": ([], "clausulas"),
            "sem texto": ([{**base[0], "texto": " "}] + base[1:], "texto"),
            "sem título": ([{**base[0], "titulo": ""}] + base[1:], "titulo"),
            "título repetido": (base + [dict(base[0])], "titulo"),
            "obrigatório que não é booleano": (
                [{**base[0], "obrigatorio": "sim"}] + base[1:],
                "obrigatorio",
            ),
            "validade fora do limite": (
                [{**base[0], "validade_dias": 0}] + base[1:],
                "validade_dias",
            ),
            "validade booleana": (
                [{**base[0], "validade_dias": True}] + base[1:],
                "validade_dias",
            ),
            "cláusula que não é objeto": (["texto"], "clausulas"),
        }
        for nome, (clausulas, campo) in casos.items():
            with self.subTest(nome):
                resposta = self.publicar(self.token_admin(), clausulas)
                self.assertEqual(resposta.status_code, 400, resposta.content)
                self.assertEqual(resposta.json()["field"], campo)

    def test_a_mensagem_de_erro_nao_devolve_o_que_foi_digitado(self):
        digitado = "<script>alert(1)</script>"
        base = self.vigentes()

        resposta = self.publicar(
            self.token_admin(), [{**base[0], "titulo": digitado, "texto": " "}]
        )

        self.assertEqual(resposta.status_code, 400)
        self.assertNotIn(digitado, resposta.content.decode())
        self.assertIn("Cláusula 1", resposta.json()["detail"])

    def test_corpo_sem_lista_de_clausulas_e_recusado(self):
        resposta = self.client.post(
            "/api/termos/documentos/",
            data=json.dumps({"outra": 1}),
            content_type="application/json",
            **self.auth(self.token_admin()),
        )

        self.assertEqual(resposta.status_code, 400)

    def test_limite_de_clausulas(self):
        clausulas = [
            {"titulo": f"C{i}", "texto": "t", "obrigatorio": False, "validade_dias": 30}
            for i in range(termos.CLAUSULAS_MAXIMO + 1)
        ]

        resposta = self.publicar(self.token_admin(), clausulas)

        self.assertEqual(resposta.status_code, 400)


class HistoricoDoUsuarioTests(VersaoBase):
    def test_sem_resposta_o_historico_e_vazio(self):
        token = self.login()["token"]

        resposta = self.historico(token)

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["documentos"], [])

    def test_historico_mostra_o_documento_respondido_com_texto_e_resposta(self):
        token = self.login()["token"]
        self.aceitar_obrigatorios(token)
        self.responder(token, [{"termo_id": self.opcional().id, "aceito": False}])

        documentos = self.historico(token).json()["documentos"]

        self.assertEqual(len(documentos), 1)
        doc = documentos[0]
        self.assertEqual(doc["documento"]["numero"], 1)
        self.assertTrue(doc["vigente"])
        self.assertEqual(
            len(doc["clausulas"]), Termo.objects.filter(ativo=True).count()
        )
        for clausula in doc["clausulas"]:
            termo = Termo.objects.get(pk=clausula["termo_id"])
            self.assertEqual(clausula["texto"], termo.texto)
            self.assertEqual(clausula["obrigatorio"], termo.obrigatorio)
            self.assertEqual(clausula["aceito"], termo.obrigatorio)
            self.assertNotIn("versao", clausula)

    def test_clausula_nao_respondida_vem_com_aceito_nulo(self):
        token = self.login()["token"]
        self.aceitar_obrigatorios(token)

        clausulas = self.historico(token).json()["documentos"][0]["clausulas"]

        opcional = next(c for c in clausulas if not c["obrigatorio"])
        self.assertIsNone(opcional["aceito"])
        self.assertIsNone(opcional["respondido_em"])

    def test_versao_antiga_continua_legivel_com_o_texto_que_o_usuario_viu(self):
        token = self.login()["token"]
        self.usar(token)
        titulo = self.titulo_obrigatorio()
        texto_antigo = Termo.objects.get(ativo=True, titulo=titulo).texto

        self.publicar_mudando(titulo, texto="Texto reescrito")

        documentos = self.historico(token).json()["documentos"]
        self.assertEqual(len(documentos), 1)
        self.assertFalse(documentos[0]["vigente"])
        lido = {c["titulo"]: c["texto"] for c in documentos[0]["clausulas"]}
        self.assertEqual(lido[titulo], texto_antigo)

    def test_depois_de_responder_a_versao_nova_o_historico_guarda_as_duas(self):
        token = self.login()["token"]
        self.usar(token)
        self.publicar_mudando(self.titulo_obrigatorio(), texto="Texto reescrito")
        self.usar(token)

        documentos = self.historico(token).json()["documentos"]

        self.assertEqual([d["documento"]["numero"] for d in documentos], [2, 1])
        self.assertEqual([d["vigente"] for d in documentos], [True, False])

    def test_so_aparecem_as_versoes_que_o_usuario_respondeu(self):
        token = self.login()["token"]
        self.usar(token)
        self.publicar_mudando(self.titulo_obrigatorio(), texto="B")
        self.publicar_mudando(self.titulo_obrigatorio(), texto="C")

        documentos = self.historico(token).json()["documentos"]

        self.assertEqual([d["documento"]["numero"] for d in documentos], [1])

    def test_usuario_nao_ve_o_historico_de_outro(self):
        token = self.login()["token"]
        self.usar(token)
        admin = self.token_admin()

        self.assertEqual(self.historico(admin).json()["documentos"], [])

    def test_revogar_o_opcional_aparece_na_mesma_versao(self):
        token = self.login()["token"]
        self.usar(token)
        self.responder(token, [{"termo_id": self.opcional().id, "aceito": False}])

        clausulas = self.historico(token).json()["documentos"][0]["clausulas"]

        opcional = next(c for c in clausulas if not c["obrigatorio"])
        self.assertIs(opcional["aceito"], False)

    def test_exige_login(self):
        resposta = self.client.get("/api/auth/termos/historico/")

        self.assertEqual(resposta.status_code, 401)

    def test_funciona_com_termo_obrigatorio_pendente(self):
        token = self.login()["token"]

        resposta = self.historico(token)

        self.assertEqual(resposta.status_code, 200)

    def test_respostas_antigas_sem_documento_ficam_num_grupo_proprio(self):
        token = self.login()["token"]
        self.usar(token)
        with sem_trava_de_prova():
            AceiteTermo.objects.update(documento=None, hash_documento="")

        documentos = self.historico(token).json()["documentos"]

        self.assertEqual(len(documentos), 1)
        self.assertIsNone(documentos[0]["documento"])
        self.assertFalse(documentos[0]["vigente"])
        self.assertEqual(
            len(documentos[0]["clausulas"]), Termo.objects.filter(ativo=True).count()
        )
