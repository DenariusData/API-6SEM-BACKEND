"""
Carrega o arquivo de exclusões no banco depois de restaurar os usuários
(AKA-119). Só acrescenta ao registro, nunca remove nem altera.

Em seguida, aplique as exclusões:

    python manage.py importar_exclusoes --arquivo /caminho/exclusoes-AAAA-MM-DD.csv
    python manage.py reaplicar_exclusoes
"""

from django.core.management.base import BaseCommand, CommandError

from core_api.services.auth import registro_exclusoes


class Command(BaseCommand):
    help = "Carrega no registro os titulares excluídos de um arquivo CSV."

    def add_arguments(self, parser):
        parser.add_argument(
            "--arquivo", required=True, help="Caminho do arquivo a carregar."
        )

    def handle(self, *args, **opcoes):
        try:
            resultado = registro_exclusoes.importar(opcoes["arquivo"])
        except OSError as erro:
            raise CommandError(f"Não consegui ler o arquivo: {erro}")
        self.stdout.write(
            f"Linhas lidas: {resultado['lidos']} · novas no registro: "
            f"{resultado['novos']} · linhas inválidas ignoradas: "
            f"{resultado['invalidos']}"
        )
        self.stdout.write("Agora rode: python manage.py reaplicar_exclusoes")
