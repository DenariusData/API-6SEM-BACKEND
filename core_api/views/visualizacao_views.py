"""
Endpoints de visualização segura do documento (AKA-48 / S2-43).

    GET /api/documents/<id>/visualizar/        {total_paginas, titulo} + log
    GET /api/documents/<id>/paginas/<n>/       página n como PNG com marca d'água
    GET /api/documents/<id>/paginas/<n>/highlight/?excerpt=<id do trecho>
                                               retângulos do trecho na página (AKA-71)

O PDF original nunca sai do servidor: o navegador só recebe imagens.
As regras (arquivo, cache, marca, log) ficam em services/visualizacao.py; a
busca do trecho na página fica em services/excerpt_highlight.py.

Status: 401 sem token · 403 sem permissão no documento (só a mensagem de acesso
não autorizado, D11) ou usuário sem perfil operacional · 404 documento
inexistente, página fora do intervalo ou trecho que não é do documento ·
415 documento que não é PDF.
"""

import uuid
from zoneinfo import ZoneInfo

from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core_api.models import Chunk, Documento
from core_api.services import acesso_negado, excerpt_highlight, visualizacao
from core_api.services.consulta_documentos import nomes_dos_usuarios, pode_ver
from core_api.utils.jwt_auth import require_auth

NAO_ENCONTRADO = "Documento não encontrado."
PAGE_NOT_FOUND = "Página não encontrada."
EXCERPT_NOT_FOUND = "Excerpt not found."
# Horário mostrado na marca d'água (o projeto guarda tudo em UTC).
FUSO_DA_MARCA = ZoneInfo("America/Sao_Paulo")


def _sem_cache(resposta):
    resposta["Cache-Control"] = "no-store"
    resposta["Pragma"] = "no-cache"
    resposta["X-Content-Type-Options"] = "nosniff"
    return resposta


def _erro(detalhe, status):
    return _sem_cache(JsonResponse({"detail": detalhe}, status=status))


def _usuario_id(request):
    try:
        return uuid.UUID(str(request.auth_user["sub"]))
    except (KeyError, ValueError):
        return None


def _documento_visivel(request, documento_id):
    """(documento, caminho_do_pdf, None) ou (None, None, resposta de erro).

    Sem permissão: 403 com o corpo fixo de acesso não autorizado (D11), antes
    de olhar o arquivo e sem nada do documento. Inexistente: 404."""
    usuario_id = _usuario_id(request)
    if usuario_id is None:
        return None, None, _erro("Token inválido.", 401)
    documento = Documento.objects.filter(pk=documento_id).first()
    if documento is None:
        return None, None, _erro(NAO_ENCONTRADO, 404)
    if not pode_ver(documento, usuario_id, request.auth_user.get("role")):
        return (
            None,
            None,
            _sem_cache(JsonResponse(acesso_negado.corpo(), status=403)),
        )
    try:
        caminho = visualizacao.caminho_do_pdf(documento)
    except visualizacao.FormatoNaoSuportado as e:
        return None, None, _erro(str(e), 415)
    except visualizacao.ArquivoIndisponivel as e:
        return None, None, _erro(str(e), 404)
    return documento, caminho, None


@require_http_methods(["GET"])
@require_auth
def visualizar_documento_view(request, documento_id):
    """GET /api/documents/<id>/visualizar/ -> {total_paginas, titulo}.
    Grava VISUALIZACAO no LogAcesso (sem IP: AKA-80)."""
    documento, caminho, erro = _documento_visivel(request, documento_id)
    if erro:
        return erro
    if not visualizacao.registrar_visualizacao(documento, _usuario_id(request)):
        return _erro("Perfil operacional não encontrado para este usuário.", 403)
    return _sem_cache(
        JsonResponse(
            {
                "total_paginas": visualizacao.total_paginas(caminho),
                "titulo": documento.titulo,
            },
            status=200,
        )
    )


@require_http_methods(["GET"])
@require_auth
def pagina_documento_view(request, documento_id, numero):
    """GET /api/documents/<id>/paginas/<n>/ -> image/png com marca d'água.
    Nome e e-mail da marca vêm do usuário do token, nunca do front."""
    documento, caminho, erro = _documento_visivel(request, documento_id)
    if erro:
        return erro
    if not 1 <= numero <= visualizacao.total_paginas(caminho):
        return _erro(PAGE_NOT_FOUND, 404)

    usuario_id = _usuario_id(request)
    nome = nomes_dos_usuarios([usuario_id]).get(usuario_id)
    texto = visualizacao.texto_da_marca(
        nome,
        request.auth_user.get("email"),
        timezone.localtime(timezone.now(), FUSO_DA_MARCA),
        documento.identificador_codigo,
    )
    png = visualizacao.pagina_com_marca(caminho, numero, texto)

    resposta = HttpResponse(png, content_type="image/png")
    resposta["Content-Disposition"] = f'inline; filename="pagina-{numero}.png"'
    return _sem_cache(resposta)


@require_http_methods(["GET"])
@require_auth
def excerpt_highlight_view(request, documento_id, numero):
    """GET /api/documents/<id>/paginas/<n>/highlight/?excerpt=<id do trecho>
    -> {"rectangles": [{x0, y0, x1, y1}]} em fração da página (AKA-71).

    Mesma permissão da página. O trecho precisa ser deste documento: trecho de
    outro documento dá 404, para não revelar texto de um documento sem acesso.
    Página sem o trecho devolve lista vazia."""
    documento, caminho, erro = _documento_visivel(request, documento_id)
    if erro:
        return erro
    if not 1 <= numero <= visualizacao.total_paginas(caminho):
        return _erro(PAGE_NOT_FOUND, 404)

    excerpt_id = request.GET.get("excerpt", "")
    chunk = None
    if excerpt_id.isdigit():
        chunk = Chunk.objects.filter(pk=int(excerpt_id), documento=documento).first()
    if chunk is None:
        return _erro(EXCERPT_NOT_FOUND, 404)

    rectangles = excerpt_highlight.excerpt_rectangles_in_pdf(
        caminho, numero, chunk.texto
    )
    return _sem_cache(JsonResponse({"rectangles": rectangles}, status=200))
