"""
Backup próprio do registro de exclusões (AKA-119).

O registro (`exclusao_titular`: só o uuid e a data) vive dentro do banco de
credenciais. Se o servidor inteiro for perdido, ele se perde junto, e um
backup completo mais antigo traria de volta quem excluiu a conta depois dele.

Para isso não acontecer, o registro tem um arquivo próprio: pequeno, sem dado
pessoal, gerado com mais frequência que o backup dos usuários e guardado fora
do servidor do banco. Formato CSV, uma linha por titular excluído:

    usuario_id,excluido_em
    a9802718-f718-40b5-b979-e1e12e2d403b,2026-12-03T17:05:56.576781+00:00

Na restauração: restaure os usuários, carregue este arquivo (`importar`) e
aplique as exclusões (`reaplicar_exclusoes`).
"""

import csv
import os
import uuid
from datetime import datetime
from datetime import timezone as fuso

from credenciais.models import ExclusaoTitular

CABECALHO = ["usuario_id", "excluido_em"]


def exportar(caminho: str) -> int:
    """Grava o registro inteiro no arquivo. Devolve quantas linhas gravou."""
    registros = list(
        ExclusaoTitular.objects.using("credenciais_db")
        .order_by("excluido_em", "usuario_id")
        .values_list("usuario_id", "excluido_em")
    )
    # Escreve num arquivo temporário e troca no fim: um erro no meio do caminho
    # nunca deixa o backup anterior pela metade.
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", newline="", encoding="utf-8") as arquivo:
        escritor = csv.writer(arquivo)
        escritor.writerow(CABECALHO)
        for usuario_id, excluido_em in registros:
            escritor.writerow([str(usuario_id), excluido_em.isoformat()])
    os.replace(temporario, caminho)
    return len(registros)


def _ler_linha(linha):
    """Devolve (uuid, datetime) ou None se a linha não for válida."""
    if len(linha) != 2:
        return None
    try:
        usuario_id = uuid.UUID(linha[0].strip())
        excluido_em = datetime.fromisoformat(linha[1].strip())
    except ValueError:
        return None
    if excluido_em.tzinfo is None:
        excluido_em = excluido_em.replace(tzinfo=fuso.utc)
    return usuario_id, excluido_em


def importar(caminho: str) -> dict:
    """
    Carrega o arquivo no registro. Só acrescenta: quem já está no registro não
    muda. Linhas inválidas são ignoradas e contadas.
    Devolve {"lidos", "novos", "invalidos"}.
    """
    lidos = {}
    invalidos = 0
    with open(caminho, newline="", encoding="utf-8") as arquivo:
        for numero, linha in enumerate(csv.reader(arquivo)):
            if not linha or (numero == 0 and linha == CABECALHO):
                continue
            lida = _ler_linha(linha)
            if lida is None:
                invalidos += 1
                continue
            lidos.setdefault(lida[0], lida[1])

    existentes = set(
        ExclusaoTitular.objects.using("credenciais_db")
        .filter(usuario_id__in=lidos)
        .values_list("usuario_id", flat=True)
    )
    novos = [
        ExclusaoTitular(usuario_id=usuario_id, excluido_em=excluido_em)
        for usuario_id, excluido_em in lidos.items()
        if usuario_id not in existentes
    ]
    ExclusaoTitular.objects.using("credenciais_db").bulk_create(
        novos, ignore_conflicts=True
    )
    return {"lidos": len(lidos), "novos": len(novos), "invalidos": invalidos}
