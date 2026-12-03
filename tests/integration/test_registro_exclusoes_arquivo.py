"""Backup próprio do registro de exclusões (AKA-119).

O arquivo guarda só o uuid e a data de quem excluiu a conta. Serve para
refazer as exclusões quando o banco inteiro é perdido e o último backup dos
usuários é mais antigo que algumas exclusões.
"""

import io
import os
import tempfile
import uuid
from datetime import datetime, timezone

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import TransactionTestCase

from core_api.services.auth.autenticacao import AuthService
from core_api.services.auth.exclusao_conta import excluir_conta
from credenciais.models import ExclusaoTitular, Papel, Usuario


class RegistroExclusoesArquivoTests(TransactionTestCase):
    databases = {"default", "credenciais_db"}

    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        self.arquivo = os.path.join(self.pasta.name, "exclusoes.csv")

    def criar(self, email):
        return AuthService.create_user(
            {
                "email": email,
                "password": "x12345",
                "name": email,
                "role": Papel.ENGENHARIA,
            }
        )

    def registrar(self, usuario_id, dia=3):
        return ExclusaoTitular.objects.using("credenciais_db").create(
            usuario_id=usuario_id,
            excluido_em=datetime(2026, 12, dia, 10, 0, tzinfo=timezone.utc),
        )

    def esvaziar_registro(self):
        # O banco recusa DELETE; TRUNCATE simula a perda do banco inteiro.
        with connections["credenciais_db"].cursor() as cursor:
            cursor.execute("TRUNCATE exclusao_titular")

    def exportar(self):
        saida = io.StringIO()
        call_command("exportar_exclusoes", arquivo=self.arquivo, stdout=saida)
        return saida.getvalue()

    def importar(self):
        saida = io.StringIO()
        call_command("importar_exclusoes", arquivo=self.arquivo, stdout=saida)
        return saida.getvalue()

    def ler_arquivo(self):
        with open(self.arquivo, encoding="utf-8") as f:
            return f.read().splitlines()

    def test_exportar_grava_so_uuid_e_data_de_cada_excluido(self):
        a, b = uuid.uuid4(), uuid.uuid4()
        self.registrar(a, dia=3)
        self.registrar(b, dia=4)

        self.exportar()

        self.assertEqual(
            self.ler_arquivo(),
            [
                "usuario_id,excluido_em",
                f"{a},2026-12-03T10:00:00+00:00",
                f"{b},2026-12-04T10:00:00+00:00",
            ],
        )

    def test_exportar_sem_exclusoes_grava_so_o_cabecalho(self):
        saida = self.exportar()

        self.assertEqual(self.ler_arquivo(), ["usuario_id,excluido_em"])
        self.assertIn("Exclusões exportadas: 0", saida)

    def test_exportar_troca_o_arquivo_anterior_sem_deixar_temporario(self):
        with open(self.arquivo, "w", encoding="utf-8") as f:
            f.write("conteudo antigo\n")

        self.exportar()

        self.assertEqual(self.ler_arquivo(), ["usuario_id,excluido_em"])
        self.assertEqual(os.listdir(self.pasta.name), ["exclusoes.csv"])

    def test_exportar_em_pasta_que_nao_existe_falha_com_mensagem(self):
        self.arquivo = os.path.join(self.pasta.name, "nao-existe", "x.csv")

        with self.assertRaises(CommandError):
            self.exportar()

    def test_importar_recarrega_o_registro_perdido_com_as_datas_originais(self):
        a, b = uuid.uuid4(), uuid.uuid4()
        self.registrar(a, dia=3)
        self.registrar(b, dia=4)
        self.exportar()
        self.esvaziar_registro()

        saida = self.importar()

        registros = {
            r.usuario_id: r.excluido_em
            for r in ExclusaoTitular.objects.using("credenciais_db").all()
        }
        self.assertEqual(set(registros), {a, b})
        self.assertEqual(registros[a].day, 3)
        self.assertEqual(registros[b].day, 4)
        self.assertIn("novas no registro: 2", saida)

    def test_importar_duas_vezes_nao_duplica_nem_muda_nada(self):
        a = uuid.uuid4()
        self.registrar(a)
        self.exportar()

        self.importar()
        saida = self.importar()

        self.assertEqual(ExclusaoTitular.objects.using("credenciais_db").count(), 1)
        self.assertIn("novas no registro: 0", saida)

    def test_importar_nao_altera_a_data_de_quem_ja_esta_no_registro(self):
        a = uuid.uuid4()
        self.registrar(a, dia=3)
        with open(self.arquivo, "w", encoding="utf-8") as f:
            f.write(f"usuario_id,excluido_em\n{a},2026-12-20T10:00:00+00:00\n")

        self.importar()

        registro = ExclusaoTitular.objects.using("credenciais_db").get(usuario_id=a)
        self.assertEqual(registro.excluido_em.day, 3)

    def test_importar_ignora_linhas_invalidas_e_conta_quantas(self):
        a = uuid.uuid4()
        with open(self.arquivo, "w", encoding="utf-8") as f:
            f.write(
                "usuario_id,excluido_em\n"
                f"{a},2026-12-03T10:00:00+00:00\n"
                "isso-nao-e-uuid,2026-12-03T10:00:00+00:00\n"
                f"{uuid.uuid4()},data-quebrada\n"
                "so-uma-coluna\n"
                "\n"
            )

        saida = self.importar()

        ids = set(
            ExclusaoTitular.objects.using("credenciais_db").values_list(
                "usuario_id", flat=True
            )
        )
        self.assertEqual(ids, {a})
        self.assertIn("linhas inválidas ignoradas: 3", saida)

    def test_importar_aceita_data_sem_fuso_como_utc(self):
        a = uuid.uuid4()
        with open(self.arquivo, "w", encoding="utf-8") as f:
            f.write(f"usuario_id,excluido_em\n{a},2026-12-03T10:00:00\n")

        self.importar()

        registro = ExclusaoTitular.objects.using("credenciais_db").get(usuario_id=a)
        self.assertEqual(registro.excluido_em.hour, 10)
        self.assertEqual(registro.excluido_em.utcoffset().total_seconds(), 0)

    def test_importar_arquivo_inexistente_falha_com_mensagem(self):
        with self.assertRaises(CommandError):
            self.importar()

    def test_banco_perdido_titular_excluido_depois_do_backup_e_apagado_de_novo(self):
        # Segunda: backup dos usuários. Quarta: a Maria exclui a conta e o
        # arquivo de exclusões é gerado. Quinta: o banco é perdido e os
        # usuários voltam do backup de segunda, com a Maria dentro.
        admin = self.criar("admin@akaer.com.br")
        maria = self.criar("maria@akaer.com.br")
        linha_maria = Usuario.objects.using("credenciais_db").get(id=maria["id"])
        excluir_conta(maria["id"], maria["id"])
        self.exportar()

        self.esvaziar_registro()
        Usuario.objects.using("credenciais_db").create(
            id=linha_maria.id,
            nome=linha_maria.nome,
            email=linha_maria.email,
            senha_hash=linha_maria.senha_hash,
            papel_id=Papel.ENGENHARIA,
        )
        self.assertTrue(
            Usuario.objects.using("credenciais_db").filter(id=maria["id"]).exists()
        )

        self.importar()
        call_command("reaplicar_exclusoes", stdout=io.StringIO())

        self.assertFalse(
            Usuario.objects.using("credenciais_db").filter(id=maria["id"]).exists()
        )
        self.assertTrue(
            Usuario.objects.using("credenciais_db").filter(id=admin["id"]).exists()
        )
