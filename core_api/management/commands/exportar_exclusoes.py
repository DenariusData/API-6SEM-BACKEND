"""
Grava o registro de exclusões num arquivo próprio (AKA-119).

O arquivo tem só o uuid e a data de cada titular excluído, sem dado pessoal.
Gere com mais frequência que o backup dos usuários e guarde fora do servidor
do banco. Veja `core_api/services/auth/registro_exclusoes.py`.

    python manage.py exportar_exclusoes --arquivo /caminho/exclusoes-AAAA-MM-DD.csv
"""

from django.core.management.base import BaseCommand, CommandError

from core_api.services.auth import registro_exclusoes


class Command(BaseCommand):
    help = "Exporta o registro de titulares excluídos para um arquivo CSV."

    def add_arguments(self, parser):
        parser.add_argument(
            "--arquivo", required=True, help="Caminho do arquivo a gravar."
        )

    def handle(self, *args, **opcoes):
        try:
            total = registro_exclusoes.exportar(opcoes["arquivo"])
        except OSError as erro:
            raise CommandError(f"Não consegui gravar o arquivo: {erro}")
        self.stdout.write(f"Exclusões exportadas: {total} · {opcoes['arquivo']}")
