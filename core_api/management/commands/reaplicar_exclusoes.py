"""
Reaplica as exclusões de conta depois de restaurar um backup (AKA-119).

Restaurar um backup antigo do `credenciais_db` traria de volta o nome, o
e-mail e a senha de quem já pediu a exclusão (LGPD art. 18, VI). Este comando
apaga de novo cada um desses titulares.

De onde vêm os ids excluídos (só uuids):
  - log de auditoria do banco de negócio: ação EXCLUIDO, entidade USUARIO;
  - arquivo de exclusões (`EXCLUSOES_ARQUIVO` ou --arquivo), que fica fora
    dos backups e cobre o caso de os dois bancos serem restaurados.

Para cada id: apaga o usuário em credenciais_db, se ele voltou, e refaz a
limpeza do banco de negócio (perguntas, permissões, dados do perfil). Cada
titular apagado de novo vai para o log de auditoria.

Uso, logo depois de restaurar o backup e antes de liberar o sistema:

    python manage.py reaplicar_exclusoes --simular   # só mostra
    python manage.py reaplicar_exclusoes
"""

import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core_api.models import AcaoAuditoria, EntidadeAuditoria, LogAuditoria
from core_api.services.auditoria import registrar_acao
from core_api.services.auth.exclusao_conta import descaracterizar_negocio
from credenciais.models import Usuario


def ids_do_log() -> set:
    ids = set()
    for registro in LogAuditoria.objects.filter(
        acao=AcaoAuditoria.EXCLUIDO, entidade=EntidadeAuditoria.USUARIO
    ).values_list("registro_id", flat=True):
        try:
            ids.add(uuid.UUID(str(registro)))
        except ValueError:
            continue
    return ids


def ids_do_arquivo(caminho) -> set:
    """Uma linha por exclusão: `uuid;data`. Linhas inválidas são ignoradas."""
    ids = set()
    for linha in Path(caminho).read_text(encoding="utf-8").splitlines():
        valor = linha.split(";", 1)[0].strip()
        if not valor:
            continue
        try:
            ids.add(uuid.UUID(valor))
        except ValueError:
            continue
    return ids


class Command(BaseCommand):
    help = "Apaga de novo os titulares excluídos que voltaram com um backup restaurado."

    def add_arguments(self, parser):
        parser.add_argument(
            "--arquivo",
            help="Arquivo de exclusões (padrão: EXCLUSOES_ARQUIVO do .env).",
        )
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Só mostra o que seria apagado, sem apagar nada.",
        )

    def handle(self, *args, **opcoes):
        ids = ids_do_log()
        caminho = opcoes.get("arquivo") or getattr(settings, "EXCLUSOES_ARQUIVO", "")
        if caminho:
            if not Path(caminho).exists():
                raise CommandError(f"Arquivo de exclusões não encontrado: {caminho}")
            ids |= ids_do_arquivo(caminho)

        voltaram = set(
            Usuario.objects.using("credenciais_db")
            .filter(id__in=ids)
            .values_list("id", flat=True)
        )
        if opcoes["simular"]:
            self.stdout.write(
                f"Exclusões conhecidas: {len(ids)} · "
                f"titulares que voltaram com o backup e seriam apagados: {len(voltaram)}"
            )
            return

        limpos = 0
        for usuario_id in sorted(ids, key=str):
            with (
                transaction.atomic(using="default"),
                transaction.atomic(using="credenciais_db"),
            ):
                negocio = descaracterizar_negocio(usuario_id)
                if usuario_id in voltaram:
                    Usuario.objects.using("credenciais_db").filter(
                        id=usuario_id
                    ).delete()
                if usuario_id in voltaram or negocio:
                    limpos += 1
                    registrar_acao(
                        None,
                        AcaoAuditoria.EXCLUIDO,
                        EntidadeAuditoria.USUARIO,
                        usuario_id,
                        campos=["reaplicado_apos_backup"],
                    )

        self.stdout.write(
            f"Exclusões conhecidas: {len(ids)} · "
            f"titulares que voltaram com o backup: {len(voltaram)} · "
            f"apagados de novo: {limpos}"
        )
