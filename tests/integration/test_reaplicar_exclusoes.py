"""Exclusão garantida depois de restaurar backup (AKA-119).

Simula a restauração de um backup recriando a linha do titular excluído em
credenciais_db (e os dados dele no banco de negócio), e confere que o comando
`reaplicar_exclusoes` apaga tudo de novo.
"""

import io
import tempfile
import uuid
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TransactionTestCase, override_settings

from core_api.management.commands.reaplicar_exclusoes import ids_do_arquivo
from core_api.models import (
    AcaoAuditoria,
    EntidadeAuditoria,
    LogAuditoria,
    PerfilOperacional,
    RegistroPergunta,
)
from core_api.services.auditoria import registrar_acao
from core_api.services.auth.autenticacao import AuthService
from core_api.services.auth.exclusao_conta import excluir_conta
from credenciais.models import Papel, Usuario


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

    def restaurar_backup(self, usuario):
        """O backup antigo traz de volta a linha e os dados do titular."""
        linha = Usuario.objects.using("credenciais_db").get(id=self.admin["id"])
        Usuario.objects.using("credenciais_db").create(
            id=usuario["id"],
            nome="Joana Teste",
            email=usuario["email"],
            senha_hash=linha.senha_hash,
            papel_id=Papel.ENGENHARIA,
        )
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

    def test_exclusao_anota_so_o_uuid_no_arquivo_fora_do_backup(self):
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        arquivo = Path(pasta) / "exclusoes.txt"

        with override_settings(EXCLUSOES_ARQUIVO=str(arquivo)):
            excluir_conta(self.joana["id"], self.joana["id"])

        conteudo = arquivo.read_text(encoding="utf-8")
        self.assertTrue(conteudo.startswith(f"{self.joana['id']};"))
        self.assertNotIn("joana@", conteudo)

    def test_arquivo_cobre_exclusao_que_o_log_restaurado_nao_tem(self):
        # Os dois bancos voltaram a um ponto antes da exclusão: o log não tem
        # a linha EXCLUIDO, mas o arquivo (guardado fora dos backups) tem.
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        arquivo = Path(pasta) / "exclusoes.txt"
        arquivo.write_text(f"{self.joana['id']};2026-11-30T10:00:00\n")

        saida = self.rodar("--arquivo", str(arquivo))

        self.assertFalse(self.existe(self.joana))
        self.assertIn("apagados de novo: 1", saida)
        self.assertTrue(self.existe(self.admin))

    def test_ignora_linhas_invalidas_do_log_e_do_arquivo(self):
        registrar_acao(
            None, AcaoAuditoria.EXCLUIDO, EntidadeAuditoria.USUARIO, "nao-e-uuid"
        )
        outro = uuid.uuid4()
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        arquivo = Path(pasta) / "exclusoes.txt"
        arquivo.write_text(f"lixo\n\n{outro};2026-11-30\n")

        self.assertEqual(ids_do_arquivo(arquivo), {outro})
        saida = self.rodar("--arquivo", str(arquivo))

        self.assertIn("apagados de novo: 0", saida)

    def test_arquivo_inexistente_e_erro(self):
        with self.assertRaises(CommandError):
            self.rodar("--arquivo", "/nao/existe.txt")
