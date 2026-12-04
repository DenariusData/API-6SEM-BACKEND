"""Versões do documento de termos (AKA-120).

Pedido do professor: um hash para cada documento, e a prova de que o usuário,
naquela data, diante do documento de hash X (que tinha aqueles termos),
aceitou x e y e recusou z.
"""

import importlib
from datetime import timedelta

from django.db import DatabaseError, connection
from django.utils import timezone

from core_api.models import AceiteTermo, DocumentoTermos, DocumentoTermosItem, Termo
from core_api.models.termo import calcular_hash_documento
from core_api.services import termos
from tests.integration.test_termos import sem_trava_de_prova
from tests.integration.test_termos_prova import ProvaBase


class DocumentoBase(ProvaBase):
    def documento_atual(self):
        return termos.documento_vigente()

    def hashes_ativos(self):
        return Termo.objects.filter(ativo=True).values_list("hash_conteudo", flat=True)


class VersaoDoDocumentoTests(DocumentoBase):
    def test_ha_uma_versao_do_documento_com_os_termos_em_vigor(self):
        documento = self.documento_atual()

        self.assertEqual(documento.hash, calcular_hash_documento(self.hashes_ativos()))
        self.assertEqual(
            set(documento.termos.values_list("id", flat=True)),
            set(Termo.objects.filter(ativo=True).values_list("id", flat=True)),
        )

    def test_versao_nova_de_um_termo_cria_versao_nova_do_documento(self):
        anterior = self.documento_atual()
        anteriores = set(anterior.termos.values_list("id", flat=True))

        resposta = self.cadastrar(self.token_admin(), versao="9.0")

        self.assertEqual(resposta.status_code, 201, resposta.content)
        novo = self.documento_atual()
        self.assertNotEqual(novo.pk, anterior.pk)
        self.assertNotEqual(novo.hash, anterior.hash)
        self.assertIn(
            resposta.json()["termo"]["id"], novo.termos.values_list("id", flat=True)
        )
        # O documento anterior continua igual, com os termos que tinha.
        anterior.refresh_from_db()
        self.assertEqual(set(anterior.termos.values_list("id", flat=True)), anteriores)

    def test_mesmo_conjunto_nao_gera_duas_versoes(self):
        antes = DocumentoTermos.objects.count()

        primeiro = termos.documento_vigente()
        segundo = termos.documento_vigente()

        self.assertEqual(primeiro.pk, segundo.pk)
        self.assertEqual(DocumentoTermos.objects.count(), max(antes, 1))

    def test_admin_ve_quem_publicou_a_versao_do_documento(self):
        admin = self.token_admin()

        self.cadastrar(admin, versao="9.0")

        self.assertEqual(str(self.documento_atual().criado_por_id), self.admin["id"])


class RespostaApontaParaODocumentoTests(DocumentoBase):
    def test_cada_resposta_aponta_para_o_documento_em_vigor(self):
        token = self.login()["token"]
        documento = self.documento_atual()

        self.usar(token)

        respostas = AceiteTermo.objects.all()
        self.assertTrue(respostas.exists())
        self.assertEqual({r.documento_id for r in respostas}, {documento.pk})
        self.assertEqual({r.hash_documento for r in respostas}, {documento.hash})

    def test_depois_de_versao_nova_as_respostas_ficam_em_documentos_diferentes(self):
        token = self.login()["token"]
        self.usar(token)
        antigo = self.documento_atual()

        self.cadastrar(self.token_admin(), titulo="Aviso de Privacidade", versao="9.0")
        self.aceitar_obrigatorios(token)

        novo = self.documento_atual()
        ultima = AceiteTermo.objects.filter(
            termo__titulo="Aviso de Privacidade"
        ).latest("criado_em", "id")
        self.assertEqual(ultima.documento_id, novo.pk)
        self.assertTrue(
            AceiteTermo.objects.filter(
                documento=antigo, usuario_id=self.eng["id"]
            ).exists()
        )

    def test_comprovante_mostra_o_documento_de_cada_resposta(self):
        token = self.login()["token"]
        self.usar(token)
        documento = self.documento_atual()

        corpo = self.comprovante(self.token_admin(), usuario_id=self.eng["id"]).json()

        primeira = corpo["respostas"][0]["documento"]
        self.assertEqual(primeira["id"], documento.pk)
        self.assertEqual(primeira["hash"], documento.hash)
        self.assertEqual(
            {t["id"] for t in primeira["termos"]},
            set(documento.termos.values_list("id", flat=True)),
        )
        self.assertIn("vigente_desde", primeira)

    def test_admin_lista_as_versoes_do_documento(self):
        admin = self.token_admin()
        self.cadastrar(admin, versao="9.0")

        resposta = self.client.get("/api/termos/documentos/", **self.auth(admin))

        self.assertEqual(resposta.status_code, 200)
        documentos = resposta.json()["documentos"]
        self.assertGreaterEqual(len(documentos), 2)
        self.assertEqual(documentos[0]["id"], self.documento_atual().pk)
        self.assertTrue(all(len(d["hash"]) == 64 and d["termos"] for d in documentos))

    def test_so_administrador_lista_as_versoes(self):
        token = self.login()["token"]
        self.aceitar_obrigatorios(token)

        resposta = self.client.get("/api/termos/documentos/", **self.auth(token))

        self.assertEqual(resposta.status_code, 403)
        self.assertEqual(self.client.get("/api/termos/documentos/").status_code, 401)


class DocumentoTravadoNoBancoTests(DocumentoBase):
    def sql(self, comando, params=()):
        with connection.cursor() as cursor:
            cursor.execute(comando, params)

    def test_banco_recusa_alterar_o_hash_do_documento(self):
        documento = self.documento_atual()

        with self.assertRaises(DatabaseError):
            self.sql(
                "UPDATE documento_termos SET hash = 'x' WHERE id = %s", [documento.pk]
            )

    def test_banco_recusa_apagar_o_documento(self):
        documento = self.documento_atual()

        with self.assertRaises(DatabaseError):
            self.sql("DELETE FROM documento_termos WHERE id = %s", [documento.pk])

    def test_banco_recusa_trocar_ou_tirar_termo_do_documento(self):
        item = DocumentoTermosItem.objects.filter(
            documento=self.documento_atual()
        ).first()

        for comando in (
            "UPDATE documento_termos_item SET termo_id = termo_id WHERE id = %s",
            "DELETE FROM documento_termos_item WHERE id = %s",
        ):
            with self.subTest(comando=comando), self.assertRaises(DatabaseError):
                with connection.cursor() as cursor, self._savepoint():
                    cursor.execute(comando, [item.pk])

    def test_banco_recusa_trocar_o_documento_da_resposta(self):
        self.usar(self.login()["token"])
        aceite = AceiteTermo.objects.first()

        with self.assertRaises(DatabaseError):
            self.sql(
                "UPDATE aceite_termo SET documento_id = NULL WHERE id = %s", [aceite.pk]
            )

    def _savepoint(self):
        from django.db import transaction

        return transaction.atomic()


class VerificarDocumentoTests(DocumentoBase):
    def test_documento_com_hash_adulterado_e_apontado(self):
        documento = self.documento_atual()
        with sem_trava_de_prova():
            DocumentoTermos.objects.filter(pk=documento.pk).update(hash="0" * 64)

        problemas = termos.verificar_integridade()

        self.assertTrue(any(f"Documento {documento.pk}" in p for p in problemas))

    def test_termo_tirado_do_documento_e_apontado(self):
        self.usar(self.login()["token"])
        documento = self.documento_atual()
        with sem_trava_de_prova():
            DocumentoTermosItem.objects.filter(
                documento=documento, termo__obrigatorio=False
            ).delete()

        problemas = termos.verificar_integridade()

        self.assertTrue(any(f"Documento {documento.pk}" in p for p in problemas))
        self.assertTrue(any("não faz parte do documento" in p for p in problemas))

    def test_resposta_ligada_a_outro_documento_e_apontada(self):
        token = self.login()["token"]
        self.usar(token)
        self.cadastrar(self.token_admin(), versao="9.0")
        novo = self.documento_atual()
        with sem_trava_de_prova():
            AceiteTermo.objects.exclude(documento=novo).update(documento=novo)

        problemas = termos.verificar_integridade()

        self.assertTrue(any("hash do documento" in p for p in problemas))


class RespostasAntigasTests(DocumentoBase):
    """A migration 0022 liga as respostas que já existiam ao documento, só
    quando o hash remontado pela data bate com o gravado."""

    preencher = staticmethod(
        importlib.import_module(
            "core_api.migrations.0022_documento_termos_dados_e_triggers"
        ).preencher
    )

    def rodar_migration(self):
        from django.apps import apps
        from django.db import connection as conexao

        with conexao.schema_editor() as editor:
            self.preencher(apps, editor)

    def resposta_antiga(self, token, hash_documento):
        """Uma resposta como as gravadas antes do AKA-120: sem documento."""
        self.usar(token)
        with sem_trava_de_prova():
            AceiteTermo.objects.update(documento=None, hash_documento=hash_documento)
            DocumentoTermosItem.objects.all().delete()
            DocumentoTermos.objects.all().delete()
            AceiteTermo.objects.update(criado_em=timezone.now() + timedelta(seconds=1))

    def test_resposta_com_hash_que_bate_e_ligada_ao_documento(self):
        token = self.login()["token"]
        self.resposta_antiga(token, calcular_hash_documento(self.hashes_ativos()))

        with sem_trava_de_prova():
            self.rodar_migration()

        documentos = {r.documento_id for r in AceiteTermo.objects.all()}
        self.assertEqual(len(documentos), 1)
        self.assertIsNotNone(documentos.pop())
        self.assertEqual(termos.verificar_integridade(), [])

    def test_resposta_cujo_hash_nao_bate_fica_sem_documento(self):
        token = self.login()["token"]
        self.resposta_antiga(token, "f" * 64)

        with sem_trava_de_prova():
            self.rodar_migration()

        self.assertEqual({r.documento_id for r in AceiteTermo.objects.all()}, {None})

    def test_resposta_sem_hash_do_conjunto_fica_sem_documento(self):
        token = self.login()["token"]
        self.resposta_antiga(token, "")

        with sem_trava_de_prova():
            self.rodar_migration()

        self.assertEqual({r.documento_id for r in AceiteTermo.objects.all()}, {None})


class FolhaNovaTests(DocumentoBase):
    """AKA-121: mudou qualquer parte, o documento é outro (uma folha nova) e o
    usuário responde de novo a todos os termos dele."""

    def pendentes_ids(self, token):
        corpo = self.client.get(
            "/api/auth/termos-pendentes/", **self.auth(token)
        ).json()
        return {t["id"] for t in corpo["termos"]}

    def test_versao_nova_de_uma_parte_pede_todos_os_termos_de_novo(self):
        token = self.login()["token"]
        self.usar(token)
        self.assertEqual(self.pendentes_ids(token), set())

        self.cadastrar(self.token_admin(), titulo="Aviso de Privacidade", versao="9.0")

        ativos = set(Termo.objects.filter(ativo=True).values_list("id", flat=True))
        self.assertEqual(self.pendentes_ids(token), ativos)

    def test_versao_nova_de_um_opcional_bloqueia_ate_aceitar_a_folha_nova(self):
        token = self.login()["token"]
        self.usar(token)
        self.assertFalse(termos.tem_obrigatorio_pendente(self.eng["id"]))

        self.cadastrar(
            self.token_admin(),
            titulo=self.opcional().titulo,
            versao="9.0",
            obrigatorio=False,
        )

        self.assertTrue(termos.tem_obrigatorio_pendente(self.eng["id"]))
        self.aceitar_obrigatorios(token)
        self.assertFalse(termos.tem_obrigatorio_pendente(self.eng["id"]))

    def test_respostas_da_folha_antiga_continuam_guardadas(self):
        token = self.login()["token"]
        self.usar(token)
        antigo = self.documento_atual()
        antes = AceiteTermo.objects.filter(documento=antigo).count()

        self.cadastrar(self.token_admin(), titulo="Aviso de Privacidade", versao="9.0")
        self.usar(token)

        self.assertEqual(AceiteTermo.objects.filter(documento=antigo).count(), antes)
        self.assertTrue(
            AceiteTermo.objects.filter(documento=self.documento_atual()).exists()
        )

    def test_resposta_sem_documento_nao_vale_e_pede_a_folha_atual(self):
        token = self.login()["token"]
        self.usar(token)
        with sem_trava_de_prova():
            AceiteTermo.objects.update(documento=None)

        self.assertTrue(termos.tem_obrigatorio_pendente(self.eng["id"]))
