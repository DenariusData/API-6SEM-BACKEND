"""
Reaplica as exclusões de conta depois de restaurar um backup (AKA-119).

Restaurar um backup antigo do `credenciais_db` traria de volta o nome, o
e-mail e a senha de quem já pediu a exclusão (LGPD art. 18, VI). Este comando
apaga de novo cada um desses titulares e refaz a limpeza do banco de negócio.

De onde vêm os ids excluídos (só uuids), dois lugares no banco:
  - tabela `exclusao_titular` do `credenciais_db` (o backup deixa essa tabela
    de fora, então ela não volta no tempo);
  - log de auditoria do banco de negócio: ação EXCLUIDO, entidade USUARIO
    (cobre exclusões anteriores à tabela e o caso de só o credenciais_db
    ter sido restaurado).

Os ids do log que ainda não estão na tabela entram nela, para o trigger e a
função do banco (migration credenciais 0004) valerem para eles também.

Para cada id: apaga o usuário em credenciais_db, se ele voltou, e refaz a
limpeza do banco de negócio (perguntas, permissões, dados do perfil). Cada
titular apagado de novo vai para o log de auditoria.

Uso, logo depois de restaurar o backup e antes de liberar o sistema:

    python manage.py reaplicar_exclusoes --simular   # só mostra
    python manage.py reaplicar_exclusoes
"""

import uuid

from django.core.management.base import BaseCommand

from core_api.models import AcaoAuditoria, EntidadeAuditoria, LogAuditoria
from core_api.services.auth.exclusao_conta import reaplicar_exclusao
from credenciais.models import ExclusaoTitular, Usuario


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


def ids_da_tabela() -> set:
    return set(
        ExclusaoTitular.objects.using("credenciais_db").values_list(
            "usuario_id", flat=True
        )
    )


class Command(BaseCommand):
    help = "Apaga de novo os titulares excluídos que voltaram com um backup restaurado."

    def add_arguments(self, parser):
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Só mostra o que seria apagado, sem apagar nada.",
        )

    def handle(self, *args, **opcoes):
        ids = ids_da_tabela() | ids_do_log()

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

        limpos = sum(
            reaplicar_exclusao(usuario_id, usuario_id in voltaram)
            for usuario_id in sorted(ids, key=str)
        )

        self.stdout.write(
            f"Exclusões conhecidas: {len(ids)} · "
            f"titulares que voltaram com o backup: {len(voltaram)} · "
            f"apagados de novo: {limpos}"
        )
