"""Exclusão garantida depois de restaurar backup, direto no banco (AKA-119).

Cada exclusão grava o uuid em `exclusao_titular`, no próprio credenciais_db.
O banco impõe a regra (trigger e função da migration credenciais 0004) e o
comando `reaplicar_exclusoes` junta a tabela com o log de auditoria.

Uma restauração COMPLETA (pg_restore --clean) carrega os dados antes de
recriar os triggers; por isso os testes que simulam esse caso desligam o
trigger só durante a recarga da linha do titular.
"""

import io
import uuid
from contextlib import contextmanager

from django.core.management import call_command
from django.db import DatabaseError, connections
from django.test import TransactionTestCase

from core_api.models import (
    AcaoAuditoria,
    EntidadeAuditoria,
    LogAuditoria,
    PerfilOperacional,
    RegistroPergunta,
)
from core_api.services.auditoria import registrar_acao
from core_api.services.auth.autenticacao import (
    ERRO_CREDENCIAIS_INVALIDAS,
    AuthService,
)
from core_api.services.auth.exclusao_conta import excluir_conta
from credenciais.models import ExclusaoTitular, Papel, Usuario


class ReaplicarExclusoesTests(TransactionTestCase):
    databases = {"default", "credenciais_db"}

    def setUp(self):
        self.admin = self.criar("admin@akaer.com.br", Papel.ADMINISTRADOR)
        self.joana = self.criar("joana@akaer.com.br", Papel.ENGENHARIA)

    def criar(self, email, papel):
        return AuthService.create_user(
            {"email": email, "password": "x12345", "name": email, "role": papel}
        )

    def pergunta(self, usuario_id):
        return RegistroPergunta.objects.create(
            usuario_id=usuario_id,
            pergunta="Meu ramal é 1234",
            encontrou=False,
            tempo_busca_ms=1,
            tempo_ia_ms=1,
            tempo_total_ms=2,
        )

    @contextmanager
    def sem_trigger_de_exclusao(self):
        """Restauração completa: os dados entram antes de o trigger existir."""
        with connections["credenciais_db"].cursor() as cursor:
            cursor.execute("ALTER TABLE usuario DISABLE TRIGGER trg_usuario_excluido")
        try:
            yield
        finally:
            with connections["credenciais_db"].cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE usuario ENABLE TRIGGER trg_usuario_excluido"
                )

    def recriar_linha(self, usuario):
        linha = Usuario.objects.using("credenciais_db").get(id=self.admin["id"])
        Usuario.objects.using("credenciais_db").create(
            id=usuario["id"],
            nome="Joana Teste",
            email=usuario["email"],
            senha_hash=linha.senha_hash,
            papel_id=Papel.ENGENHARIA,
        )

    def restaurar_backup(self, usuario):
        """O backup antigo traz de volta a linha e os dados do titular."""
        with self.sem_trigger_de_exclusao():
            self.recriar_linha(usuario)
        PerfilOperacional.objects.filter(usuario_id=usuario["id"]).update(
            matricula="AK-55501", cargo="Engenheira"
        )
        self.pergunta(usuario["id"])

    def rodar(self, *args):
        saida = io.StringIO()
        call_command("reaplicar_exclusoes", *args, stdout=saida)
        return saida.getvalue()

    def existe(self, usuario):
        return Usuario.objects.using("credenciais_db").filter(id=usuario["id"]).exists()

    def esvaziar(self, tabela, banco):
        """TRUNCATE não dispara os triggers de imutabilidade: simula o banco
        voltando no tempo."""
        with connections[banco].cursor() as cursor:
            cursor.execute(f"TRUNCATE {tabela}")

    # -- gravação no banco ------------------------------------------------

    def test_exclusao_grava_so_o_uuid_e_a_data_na_tabela_do_banco(self):
        excluir_conta(self.joana["id"], self.joana["id"])

        registro = ExclusaoTitular.objects.using("credenciais_db").get()

        self.assertEqual(str(registro.usuario_id), str(self.joana["id"]))
        self.assertIsNotNone(registro.excluido_em)
        self.assertEqual(
            sorted(f.name for f in ExclusaoTitular._meta.get_fields()),
            ["excluido_em", "usuario_id"],
        )

    def test_tabela_de_exclusoes_nao_pode_ser_alterada_nem_apagada(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        registro = ExclusaoTitular.objects.using("credenciais_db").get()

        with self.assertRaises(DatabaseError):
            ExclusaoTitular.objects.using("credenciais_db").filter(
                usuario_id=registro.usuario_id
            ).delete()
        with self.assertRaises(DatabaseError):
            ExclusaoTitular.objects.using("credenciais_db").filter(
                usuario_id=registro.usuario_id
            ).update(excluido_em=registro.excluido_em)

        self.assertEqual(ExclusaoTitular.objects.using("credenciais_db").count(), 1)

    # -- regra no banco ---------------------------------------------------

    def test_trigger_do_banco_barra_a_volta_do_titular_excluido(self):
        excluir_conta(self.joana["id"], self.joana["id"])

        self.recriar_linha(self.joana)

        self.assertFalse(self.existe(self.joana))

    def test_trigger_funciona_com_search_path_vazio_como_no_pg_restore(self):
        # O pg_restore esvazia o search_path durante a carga dos dados.
        excluir_conta(self.joana["id"], self.joana["id"])
        sql = (
            "INSERT INTO public.usuario (id, nome, email, papel, senha_hash, "
            "tentativas_login_f, ativo, criado_em) "
            "VALUES (%s, 'Joana', 'joana@akaer.com.br', 'ENGENHARIA', 'x', 0, "
            "true, now())"
        )

        with connections["credenciais_db"].cursor() as cursor:
            cursor.execute("SET search_path = ''")
            try:
                cursor.execute(sql, [str(self.joana["id"])])
                inseridas = cursor.rowcount
            finally:
                cursor.execute("RESET search_path")

        self.assertEqual(inseridas, 0)
        self.assertFalse(self.existe(self.joana))

    def test_trigger_do_banco_nao_barra_quem_nao_foi_excluido(self):
        excluir_conta(self.joana["id"], self.joana["id"])

        novo = self.criar("novo@akaer.com.br", Papel.QUALIDADE)

        self.assertTrue(self.existe(novo))

    def test_funcao_do_banco_apaga_quem_voltou_numa_restauracao_completa(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        with self.sem_trigger_de_exclusao():
            self.recriar_linha(self.joana)
        self.assertTrue(self.existe(self.joana))

        with connections["credenciais_db"].cursor() as cursor:
            cursor.execute("SELECT aplicar_exclusoes_credenciais()")
            apagados = cursor.fetchone()[0]

        self.assertEqual(apagados, 1)
        self.assertFalse(self.existe(self.joana))
        self.assertTrue(self.existe(self.admin))

    # -- comando reaplicar_exclusoes ---------------------------------------

    def test_titular_excluido_que_voltou_com_o_backup_e_apagado_de_novo(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        self.restaurar_backup(self.joana)
        self.assertTrue(self.existe(self.joana))

        saida = self.rodar()

        self.assertFalse(self.existe(self.joana))
        self.assertFalse(
            RegistroPergunta.objects.filter(usuario_id=self.joana["id"]).exists()
        )
        perfil = PerfilOperacional.objects.get(usuario_id=self.joana["id"])
        self.assertTrue(perfil.matricula.startswith("REMOVIDO-"))
        self.assertEqual(perfil.cargo, "")
        self.assertIn("apagados de novo: 1", saida)
        self.assertTrue(
            LogAuditoria.objects.filter(
                acao=AcaoAuditoria.EXCLUIDO,
                registro_id=self.joana["id"],
                campos_alterados__contains=["reaplicado_apos_backup"],
            ).exists()
        )

    def test_quem_nao_foi_excluido_nao_e_tocado(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        self.restaurar_backup(self.joana)

        self.rodar()

        self.assertTrue(self.existe(self.admin))

    def test_simular_nao_apaga_nada(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        self.restaurar_backup(self.joana)

        saida = self.rodar("--simular")

        self.assertTrue(self.existe(self.joana))
        self.assertIn("seriam apagados: 1", saida)

    def test_rodar_de_novo_nao_muda_nada(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        self.restaurar_backup(self.joana)
        self.rodar()

        saida = self.rodar()

        self.assertIn("apagados de novo: 0", saida)

    def test_a_tabela_cobre_exclusao_que_o_log_restaurado_nao_tem(self):
        # O banco de negócio voltou a um ponto antes da exclusão: o log não tem
        # a linha EXCLUIDO, mas a tabela do credenciais_db tem.
        excluir_conta(self.joana["id"], self.joana["id"])
        self.esvaziar("log_auditoria", "default")
        self.restaurar_backup(self.joana)

        saida = self.rodar()

        self.assertFalse(self.existe(self.joana))
        self.assertIn("apagados de novo: 1", saida)

    def test_o_log_cobre_exclusao_que_a_tabela_restaurada_nao_tem(self):
        # O credenciais_db voltou com a tabela de um ponto antes da exclusão,
        # mas o log do banco de negócio ainda tem a linha EXCLUIDO.
        excluir_conta(self.joana["id"], self.joana["id"])
        self.esvaziar("exclusao_titular", "credenciais_db")
        self.restaurar_backup(self.joana)

        saida = self.rodar()

        self.assertFalse(self.existe(self.joana))
        self.assertIn("apagados de novo: 1", saida)
        # e a tabela volta a ter o id, para o trigger valer de novo
        self.assertTrue(
            ExclusaoTitular.objects.using("credenciais_db")
            .filter(usuario_id=self.joana["id"])
            .exists()
        )

    def test_ignora_linhas_invalidas_do_log(self):
        registrar_acao(
            None, AcaoAuditoria.EXCLUIDO, EntidadeAuditoria.USUARIO, "nao-e-uuid"
        )
        registrar_acao(None, AcaoAuditoria.EXCLUIDO, EntidadeAuditoria.USUARIO, None)

        saida = self.rodar()

        self.assertIn("apagados de novo: 0", saida)

    # -- login ------------------------------------------------------------

    def test_login_de_quem_voltou_com_o_backup_apaga_e_recusa(self):
        excluir_conta(self.joana["id"], self.joana["id"])
        self.restaurar_backup(self.joana)

        usuario, erro = AuthService.authenticate("joana@akaer.com.br", "x12345")

        self.assertIsNone(usuario)
        self.assertEqual(erro, ERRO_CREDENCIAIS_INVALIDAS)
        self.assertFalse(self.existe(self.joana))
        self.assertFalse(
            RegistroPergunta.objects.filter(usuario_id=self.joana["id"]).exists()
        )

    def test_login_de_quem_nao_foi_excluido_continua_igual(self):
        usuario, erro = AuthService.authenticate("admin@akaer.com.br", "x12345")

        self.assertIsNone(erro)
        self.assertEqual(usuario["email"], "admin@akaer.com.br")

    def test_uuid_de_outra_pessoa_na_tabela_nao_afeta_ninguem(self):
        ExclusaoTitular.objects.using("credenciais_db").create(usuario_id=uuid.uuid4())

        saida = self.rodar()

        self.assertIn("apagados de novo: 0", saida)
        self.assertTrue(self.existe(self.admin))
        self.assertTrue(self.existe(self.joana))
