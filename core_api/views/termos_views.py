"""
Termos e consentimento (AKA-109).

    GET  /api/termos/                 todos os termos (só ADMINISTRADOR)
    POST /api/termos/                 cadastra um termo novo
    GET  /api/termos/comprovante/?usuario_id=<uuid>[&termo_id=<n>]
                                      histórico de respostas de um usuário, com
                                      os hashes (só ADMINISTRADOR)
    GET  /api/termos/documentos/      versões do documento de termos, com o
                                      número, o hash e as cláusulas de cada
                                      uma (AKA-120, só ADMINISTRADOR)
    POST /api/termos/documentos/      {clausulas: [{titulo, texto, obrigatorio,
                                      validade_dias}]} publica uma versão nova
                                      do documento inteiro (só ADMINISTRADOR)
    GET  /api/auth/termos/            termos ativos com a resposta do usuário
    GET  /api/auth/termos/historico/  versões do documento que o usuário já
                                      respondeu, em leitura, com o texto de
                                      cada cláusula e a resposta dele
    GET  /api/auth/termos-pendentes/  termos que o usuário ainda não respondeu
    POST /api/auth/termos/aceite/     {respostas: [{termo_id, aceito}]}

As rotas do usuário funcionam mesmo com termo obrigatório pendente (são elas
que resolvem a pendência). As regras ficam em services/termos.py.
"""

import json
import uuid

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core_api.services import termos
from core_api.utils.jwt_auth import require_auth, require_role, sem_exigir_termos


def _erro(detalhe, status, campo=None):
    corpo = {"detail": detalhe}
    if campo:
        corpo["field"] = campo
    return JsonResponse(corpo, status=status)


def _corpo(request):
    try:
        dados = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return dados if isinstance(dados, dict) else None


@csrf_exempt
@require_http_methods(["GET", "POST"])
@require_role("ADMINISTRADOR")
@sem_exigir_termos
def termos_admin_view(request):
    if request.method == "GET":
        return JsonResponse(
            {"termos": [termos.serializar(t) for t in termos.todos()]}, status=200
        )
    dados = _corpo(request)
    if dados is None:
        return _erro("Dados de requisição inválidos.", 400)
    try:
        termo = termos.cadastrar(request.auth_user["sub"], dados)
    except termos.DadosInvalidos as e:
        return _erro(str(e), 400, e.campo)
    return JsonResponse({"termo": termos.serializar(termo)}, status=201)


@require_http_methods(["GET"])
@require_role("ADMINISTRADOR")
@sem_exigir_termos
def termos_comprovante_view(request):
    try:
        usuario_id = uuid.UUID(request.GET.get("usuario_id", ""))
    except ValueError:
        return _erro("Informe o usuario_id (uuid).", 400, "usuario_id")
    termo_id = request.GET.get("termo_id")
    if termo_id is not None:
        if not termo_id.isdigit():
            return _erro("termo_id inválido.", 400, "termo_id")
        termo_id = int(termo_id)
    return JsonResponse(
        {
            "usuario_id": str(usuario_id),
            "respostas": termos.comprovante(usuario_id, termo_id),
        },
        status=200,
    )


@require_http_methods(["GET"])
@require_auth
@sem_exigir_termos
def meus_termos_view(request):
    lista = termos.do_usuario(request.auth_user["sub"])
    return JsonResponse(
        {"termos": [termos.serializar(t, com_resposta=True) for t in lista]}, status=200
    )


@require_http_methods(["GET"])
@require_auth
@sem_exigir_termos
def termos_pendentes_view(request):
    lista = termos.pendentes(request.auth_user["sub"])
    return JsonResponse({"termos": [termos.serializar(t) for t in lista]}, status=200)


@csrf_exempt
@require_http_methods(["POST"])
@require_auth
@sem_exigir_termos
def aceite_termos_view(request):
    dados = _corpo(request)
    if dados is None:
        return _erro("Dados de requisição inválidos.", 400)
    try:
        restantes = termos.responder(request.auth_user["sub"], dados.get("respostas"))
    except termos.DadosInvalidos as e:
        return _erro(str(e), 400, e.campo)
    return JsonResponse(
        {
            "pendentes": [termos.serializar(t) for t in restantes],
            "termos_pendentes": bool(restantes),
        },
        status=200,
    )


@csrf_exempt
@require_http_methods(["GET", "POST"])
@require_role("ADMINISTRADOR")
@sem_exigir_termos
def termos_documentos_view(request):
    if request.method == "GET":
        numeros = termos.numeros_dos_documentos()
        return JsonResponse(
            {
                "documentos": [
                    termos.serializar_documento(d, numeros) for d in termos.documentos()
                ]
            },
            status=200,
        )
    dados = _corpo(request)
    if dados is None:
        return _erro("Dados de requisição inválidos.", 400)
    try:
        documento = termos.publicar_documento(
            request.auth_user["sub"], dados.get("clausulas")
        )
    except termos.DadosInvalidos as e:
        return _erro(str(e), 400, e.campo)
    return JsonResponse(
        {"documento": termos.serializar_documento(documento)}, status=201
    )


@require_http_methods(["GET"])
@require_auth
@sem_exigir_termos
def meu_historico_termos_view(request):
    return JsonResponse(
        {"documentos": termos.historico_do_usuario(request.auth_user["sub"])},
        status=200,
    )
