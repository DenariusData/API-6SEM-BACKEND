"""
Incidentes de segurança (AKA-113). Só ADMINISTRADOR.

    GET  /api/incidentes/   incidentes confirmados, do mais recente
    POST /api/incidentes/   confirma um incidente e avisa os titulares

Corpo do POST:
    {
      "alerta_id": 123,                 # opcional: linha ALERTA_SEGURANCA
      "descricao": "...",               # o que aconteceu
      "dados_afetados": "...",
      "medidas": "...",                 # o que está sendo feito
      "recomendacoes": "...",           # opcional (há um texto padrão)
      "contato": "...",                 # para dúvidas dos titulares
      "abrangencia": "TODOS" | "SELECIONADOS",
      "usuarios": ["uuid", ...]         # quando SELECIONADOS
    }

As regras ficam em services/incidentes.py.
"""

import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core_api.services import incidentes
from core_api.utils.jwt_auth import require_role


def _erro(detalhe, status, campo=None):
    corpo = {"detail": detalhe}
    if campo:
        corpo["field"] = campo
    return JsonResponse(corpo, status=status)


@csrf_exempt
@require_http_methods(["GET", "POST"])
@require_role("ADMINISTRADOR")
def incidentes_view(request):
    if request.method == "GET":
        return JsonResponse(
            {"incidentes": [incidentes.serializar(i) for i in incidentes.todos()]},
            status=200,
        )
    try:
        dados = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _erro("Dados de requisição inválidos.", 400)
    try:
        incidente = incidentes.confirmar(request.auth_user["sub"], dados)
    except incidentes.AlertaJaConfirmado as e:
        return _erro(str(e), 409, "alerta_id")
    except incidentes.DadosInvalidos as e:
        return _erro(str(e), 400, e.campo)
    return JsonResponse({"incidente": incidentes.serializar(incidente)}, status=201)
