"""
Confere se os termos e as respostas de consentimento não foram alterados
(AKA-109).

Recalcula o hash de cada termo e confere com o gravado no cadastro; confere
também se o hash de cada resposta é o do termo a que ela aponta. Desde o
AKA-120, recalcula o hash de cada versão do documento a partir dos termos que
a formam e confere se cada resposta bate com o documento dela. Sai com erro
(código 1) se achar qualquer diferença, então serve para agendar e para provar
que nada mudou.

    python manage.py verificar_termos
"""

from django.core.management.base import BaseCommand, CommandError

from core_api.models import AceiteTermo, DocumentoTermos, Termo
from core_api.services import termos


class Command(BaseCommand):
    help = "Confere o hash dos termos e das respostas de consentimento."

    def handle(self, *args, **opcoes):
        problemas = termos.verificar_integridade()
        total = (
            f"{Termo.objects.count()} termos, "
            f"{DocumentoTermos.objects.count()} versões do documento e "
            f"{AceiteTermo.objects.count()} respostas"
        )
        if problemas:
            for problema in problemas:
                self.stderr.write(problema)
            raise CommandError(f"{len(problemas)} problema(s) em {total}.")
        self.stdout.write(f"Íntegro: {total} conferidos, nada foi alterado.")
