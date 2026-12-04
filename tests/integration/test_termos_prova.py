"""Hash dos termos e prova de consentimento (AKA-109, LGPD art. 8º, §2º).

Cenário que o teste conta: o usuário recusou receber e-mail; um dia a empresa
manda e-mail e ele diz que nunca aceitou (ou o contrário). A empresa precisa
mostrar o que ele respondeu, quando, e diante de qual versão do termo (hash).
"""

import importlib
import io
import json
import re
import uuid

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection

from core_api.models import AceiteTermo, Termo
from core_api.models.termo import calcular_hash_documento, calcular_hash_termo
from core_api.services import termos
from tests.integration.test_termos import TermosBase, sem_trava_de_prova

HASH = re.compile(r"^[0-9a-f]{64}$")


class ProvaBase(TermosBase):
    def cadastrar(self, token_admin, **dados):
        corpo = {"titulo": "Termo de Uso", "texto": "Texto novo", "versao": "3.0"}
        corpo.update(dados)
        return self.client.post(
            "/api/termos/",
            data=json.dumps(corpo),
            content_type="application/json",
            **self.auth(token_admin),
        )

    def token_admin(self):
        return self.login("admin@akaer.com.br", "admin123")["token"]

    def comprovante(self, token, **params):
        return self.client.get("/api/termos/comprovante/", params, **self.auth(token))

    def usar(self, token):
        """Aceita os obrigatórios e o opcional, como no primeiro acesso."""
        self.aceitar_obrigatorios(token)
        self.responder(token, [{"termo_id": self.opcional().id, "aceito": True}])


class HashDoTermoTests(ProvaBase):
    def test_todo_termo_tem_hash_sha256_do_proprio_conteudo(self):
        for termo in Termo.objects.all():
            self.assertRegex(termo.hash_conteudo, HASH)
            self.assertEqual(termo.hash_conteudo, termo.calcular_hash())
            self.assertTrue(termo.integro)

    def test_cadastro_calcula_o_hash_do_conteudo(self):
        resposta = self.cadastrar(self.token_admin(), texto="Texto A", versao="3.0")

        termo = Termo.objects.get(pk=resposta.json()["termo"]["id"])
        self.assertEqual(
            termo.hash_conteudo,
            calcular_hash_termo("Termo de Uso", "3.0", "Texto A", True, 365),
        )
        self.assertEqual(resposta.json()["termo"]["hash_conteudo"], termo.hash_conteudo)

    def test_mesmo_conteudo_da_o_mesmo_hash_e_qualquer_mudanca_da_outro(self):
        base = calcular_hash_termo("T", "1.0", "texto", True, 365)

        self.assertEqual(base, calcular_hash_termo("T", "1.0", "texto", True, 365))
        for outro in (
            calcular_hash_termo("T2", "1.0", "texto", True, 365),
            calcular_hash_termo("T", "1.1", "texto", True, 365),
            calcular_hash_termo("T", "1.0", "texto.", True, 365),
            calcular_hash_termo("T", "1.0", "texto", False, 365),
            calcular_hash_termo("T", "1.0", "texto", True, 30),
        ):
            self.assertNotEqual(base, outro)

    def test_nova_versao_com_o_mesmo_texto_tem_hash_diferente(self):
        token = self.token_admin()
        a = self.cadastrar(token, texto="igual", versao="3.0").json()["termo"]
        b = self.cadastrar(token, texto="igual", versao="3.1").json()["termo"]

        self.assertNotEqual(a["hash_conteudo"], b["hash_conteudo"])

    def test_calculo_da_migration_e_o_mesmo_do_codigo(self):
        # A migration 0019 tem o cálculo copiado e congelado; se alguém mudar o
        # cálculo do código, este teste avisa que os hashes antigos não batem.
        migration = importlib.import_module(
            "core_api.migrations.0019_termos_hash_prova"
        )
        for termo in Termo.objects.all():
            self.assertEqual(migration._hash_termo(termo), termo.hash_conteudo)

    def test_hash_do_conjunto_nao_depende_da_ordem_e_muda_com_um_termo_novo(self):
        self.assertEqual(
            calcular_hash_documento(["a", "b"]), calcular_hash_documento(["b", "a"])
        )
        self.assertNotEqual(
            calcular_hash_documento(["a", "b"]), calcular_hash_documento(["a", "c"])
        )

    def test_termo_adulterado_na_memoria_deixa_de_ser_integro(self):
        termo = Termo.objects.first()
        termo.texto += " adulterado"

        self.assertFalse(termo.integro)


class HashNaRespostaTests(ProvaBase):
    def test_resposta_guarda_o_hash_do_termo_e_o_do_conjunto_em_vigor(self):
        token = self.login()["token"]

        self.aceitar_obrigatorios(token)

        conjunto = calcular_hash_documento(
            Termo.objects.filter(ativo=True).values_list("hash_conteudo", flat=True)
        )
        for aceite in AceiteTermo.objects.all():
            self.assertEqual(aceite.hash_termo, aceite.termo.hash_conteudo)
            self.assertEqual(aceite.hash_documento, conjunto)

    def test_respostas_da_mesma_tela_dividem_o_lote_e_telas_diferentes_nao(self):
        token = self.login()["token"]
        self.aceitar_obrigatorios(token)
        self.responder(token, [{"termo_id": self.opcional().id, "aceito": True}])

        lotes = {
            a.termo.obrigatorio: a.lote_id for a in AceiteTermo.objects.order_by("id")
        }
        obrigatorios = AceiteTermo.objects.filter(termo__obrigatorio=True)
        self.assertEqual(obrigatorios.values("lote_id").distinct().count(), 1)
        self.assertNotEqual(lotes[True], lotes[False])

    def test_termo_novo_muda_o_hash_do_conjunto_e_pede_novo_aceite(self):
        token = self.login()["token"]
        self.usar(token)
        antes = AceiteTermo.objects.first()
        self.cadastrar(self.token_admin(), texto="Texto reescrito", versao="3.0")

        self.assertIs(self.login()["termos_pendentes"], True)
        novo = Termo.objects.get(titulo="Termo de Uso", ativo=True)
        self.responder(token, [{"termo_id": novo.id, "aceito": True}])

        resposta = AceiteTermo.objects.filter(termo=novo).get()
        self.assertEqual(resposta.hash_termo, novo.hash_conteudo)
        self.assertNotEqual(resposta.hash_termo, antes.hash_termo)
        self.assertNotEqual(resposta.hash_documento, antes.hash_documento)
        # O que ele respondeu antes continua com o hash da versão antiga.
        antes.refresh_from_db()
        self.assertEqual(antes.hash_termo, antes.termo.hash_conteudo)

    def test_aceite_criado_sem_hash_recebe_o_hash_do_termo(self):
        termo = Termo.objects.first()

        aceite = AceiteTermo.objects.create(
            usuario_id=uuid.uuid4(), termo=termo, versao=termo.versao, aceito=True
        )

        self.assertEqual(aceite.hash_termo, termo.hash_conteudo)


class ComprovanteTests(ProvaBase):
    def test_comprovante_mostra_o_que_o_usuario_respondeu_com_data_e_hash(self):
        token = self.login()["token"]
        self.usar(token)

        resposta = self.comprovante(self.token_admin(), usuario_id=self.eng["id"])

        self.assertEqual(resposta.status_code, 200, resposta.content)
        itens = resposta.json()["respostas"]
        self.assertEqual(len(itens), 3)
        for item in itens:
            termo = Termo.objects.get(pk=item["termo_id"])
            self.assertEqual(item["hash_termo"], termo.hash_conteudo)
            self.assertEqual(item["versao"], termo.versao)
            self.assertTrue(item["aceito"])
            self.assertTrue(item["integro"])
            self.assertTrue(item["vigente"])
            self.assertTrue(item["respondido_em"])

    def test_quem_aceitou_e_depois_revogou_aparece_com_as_duas_respostas(self):
        # O cenário do e-mail: a empresa prova o que valia em cada data.
        token = self.login()["token"]
        self.usar(token)
        opcional = self.opcional()
        self.responder(token, [{"termo_id": opcional.id, "aceito": False}])

        resposta = self.comprovante(
            self.token_admin(), usuario_id=self.eng["id"], termo_id=opcional.id
        )

        itens = resposta.json()["respostas"]
        self.assertEqual([i["aceito"] for i in itens], [True, False])
        self.assertEqual([i["vigente"] for i in itens], [False, True])
        self.assertEqual(itens[0]["hash_termo"], itens[1]["hash_termo"])
        self.assertLessEqual(itens[0]["respondido_em"], itens[1]["respondido_em"])

    def test_comprovante_separa_as_versoes_do_mesmo_termo_pelo_hash(self):
        token = self.login()["token"]
        self.usar(token)
        self.cadastrar(self.token_admin(), texto="Texto reescrito", versao="3.0")
        novo = Termo.objects.get(titulo="Termo de Uso", ativo=True)
        self.responder(token, [{"termo_id": novo.id, "aceito": True}])

        itens = self.comprovante(self.token_admin(), usuario_id=self.eng["id"]).json()[
            "respostas"
        ]

        uso = [i for i in itens if i["titulo"] == "Termo de Uso"]
        self.assertEqual([i["versao"] for i in uso], ["2.1", "3.0"])
        self.assertNotEqual(uso[0]["hash_termo"], uso[1]["hash_termo"])
        self.assertEqual([i["vigente"] for i in uso], [False, True])

    def test_comprovante_de_quem_nunca_respondeu_vem_vazio(self):
        resposta = self.comprovante(self.token_admin(), usuario_id=uuid.uuid4())

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["respostas"], [])

    def test_comprovante_marca_como_nao_integro_o_termo_alterado(self):
        token = self.login()["token"]
        self.usar(token)
        with sem_trava_de_prova():
            Termo.objects.filter(titulo="Termo de Uso").update(texto="adulterado")

        itens = self.comprovante(self.token_admin(), usuario_id=self.eng["id"]).json()[
            "respostas"
        ]

        uso = next(i for i in itens if i["titulo"] == "Termo de Uso")
        self.assertFalse(uso["integro"])

    def test_so_administrador_consulta_o_comprovante(self):
        token = self.login()["token"]

        resposta = self.comprovante(token, usuario_id=self.eng["id"])

        self.assertEqual(resposta.status_code, 403)

    def test_comprovante_sem_login_responde_401(self):
        resposta = self.client.get(
            "/api/termos/comprovante/", {"usuario_id": self.eng["id"]}
        )

        self.assertEqual(resposta.status_code, 401)

    def test_usuario_id_invalido_responde_400(self):
        token = self.token_admin()

        for params in ({}, {"usuario_id": "nao-e-uuid"}):
            resposta = self.comprovante(token, **params)
            self.assertEqual(resposta.status_code, 400)
            self.assertEqual(resposta.json()["field"], "usuario_id")

    def test_termo_id_invalido_responde_400(self):
        resposta = self.comprovante(
            self.token_admin(), usuario_id=self.eng["id"], termo_id="abc"
        )

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.json()["field"], "termo_id")


class TravaNoBancoTests(ProvaBase):
    """Os triggers da migration 0020 valem para qualquer caminho, não só o ORM."""

    def responder_uma(self):
        token = self.login()["token"]
        self.aceitar_obrigatorios(token)
        return AceiteTermo.objects.first()

    def sql(self, comando, params=()):
        with connection.cursor() as cursor:
            cursor.execute(comando, params)

    def test_banco_recusa_alterar_a_resposta(self):
        aceite = self.responder_uma()

        with self.assertRaises(DatabaseError):
            AceiteTermo.objects.filter(pk=aceite.pk).update(aceito=False)

    def test_banco_recusa_trocar_o_hash_da_resposta_por_sql_direto(self):
        aceite = self.responder_uma()

        with self.assertRaises(DatabaseError):
            self.sql(
                "UPDATE aceite_termo SET hash_termo = 'x' WHERE id = %s", [aceite.pk]
            )

    def test_banco_recusa_apagar_a_resposta(self):
        aceite = self.responder_uma()

        with self.assertRaises(DatabaseError):
            AceiteTermo.objects.filter(pk=aceite.pk).delete()

    def test_banco_recusa_alterar_o_conteudo_do_termo(self):
        termo = Termo.objects.get(titulo="Termo de Uso")

        for campo, valor in (
            ("texto", "outro texto"),
            ("titulo", "Outro"),
            ("versao", "9.9"),
            ("obrigatorio", False),
            ("validade_dias", 1),
            ("hash_conteudo", "x"),
        ):
            with self.subTest(campo=campo), self.assertRaises(DatabaseError):
                with connection.cursor() as cursor:
                    cursor.execute("SAVEPOINT antes")
                    try:
                        Termo.objects.filter(pk=termo.pk).update(**{campo: valor})
                    finally:
                        cursor.execute("ROLLBACK TO SAVEPOINT antes")

    def test_banco_recusa_apagar_o_termo(self):
        termo = Termo.objects.get(titulo="Termo de Uso")

        with self.assertRaises(DatabaseError):
            Termo.objects.filter(pk=termo.pk).delete()

    def test_banco_deixa_desativar_o_termo_ao_cadastrar_versao_nova(self):
        resposta = self.cadastrar(self.token_admin(), texto="Texto novo", versao="3.0")

        self.assertEqual(resposta.status_code, 201, resposta.content)
        self.assertEqual(
            Termo.objects.filter(titulo="Termo de Uso", ativo=False).count(), 1
        )


class VerificarIntegridadeTests(ProvaBase):
    def rodar(self):
        saida = io.StringIO()
        call_command("verificar_termos", stdout=saida, stderr=io.StringIO())
        return saida.getvalue()

    def test_sem_alteracao_nao_ha_problema(self):
        self.usar(self.login()["token"])

        self.assertEqual(termos.verificar_integridade(), [])
        self.assertIn(
            "Íntegro: 3 termos, 1 versões do documento e 3 respostas", self.rodar()
        )

    def test_conteudo_de_termo_alterado_e_apontado(self):
        with sem_trava_de_prova():
            Termo.objects.filter(titulo="Aviso de Privacidade").update(
                texto="trocado depois"
            )

        problemas = termos.verificar_integridade()

        self.assertEqual(len(problemas), 1)
        self.assertIn("Aviso de Privacidade", problemas[0])
        with self.assertRaises(CommandError):
            self.rodar()

    def test_resposta_com_hash_de_outro_termo_e_apontada(self):
        self.usar(self.login()["token"])
        with sem_trava_de_prova():
            AceiteTermo.objects.filter(pk=AceiteTermo.objects.first().pk).update(
                hash_termo="0" * 64
            )

        problemas = termos.verificar_integridade()

        self.assertEqual(len(problemas), 1)
        self.assertIn("Resposta", problemas[0])
        with self.assertRaises(CommandError):
            self.rodar()
