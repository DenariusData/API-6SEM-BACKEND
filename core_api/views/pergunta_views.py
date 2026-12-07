"""
View da tela de pergunta: recebe a pergunta, busca os trechos no acervo,
chama a IA e devolve a resposta com as fontes.
"""

import json
import logging
import uuid

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core_api.services.rag.pergunta import ErroIA, responder_pergunta
from core_api.services.rag.registro import registrar_pergunta
from core_api.utils.jwt_auth import require_auth

logger = logging.getLogger(__name__)

TAMANHO_MAXIMO_PERGUNTA = 1000


@csrf_exempt
@require_http_methods(["POST"])
@require_auth
def pergunta_view(request):
    """
    Endpoint da tela de pergunta.
    POST /api/perguntas/  {"pergunta": "...", "idioma": "pt-BR" | "en"}
    """
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"detail": "Dados de requisição inválidos."}, status=400)

    # Quem pergunta define o que a IA pode usar: o id vem só do token.
    try:
        usuario_id = uuid.UUID(str(request.auth_user["sub"]))
    except (KeyError, ValueError):
        return JsonResponse({"detail": "Token inválido."}, status=401)

    pergunta = str(data.get("pergunta", "")).strip()
    if not pergunta:
        return JsonResponse({"detail": "Informe a pergunta."}, status=400)
    if len(pergunta) > TAMANHO_MAXIMO_PERGUNTA:
        return JsonResponse(
            {
                "detail": "A pergunta deve ter no máximo "
                f"{TAMANHO_MAXIMO_PERGUNTA} caracteres."
            },
            status=400,
        )

    # AKA-68: os idiomas vêm da configuração (.env), não do código
    idiomas_aceitos = settings.IDIOMAS_ACEITOS
    idioma_padrao = settings.IDIOMA_PADRAO

    idioma = data.get("idioma")
    if idioma is None:
        idioma = idioma_padrao
    elif idioma not in idiomas_aceitos:
        detalhe = f"Idioma inválido. Idiomas aceitos: {', '.join(idiomas_aceitos)}."
        return JsonResponse({"detail": detalhe}, status=400)

    try:
        resultado = responder_pergunta(pergunta, idioma=idioma, usuario_id=usuario_id)
    except ErroIA:
        logger.exception("Falha ao responder a pergunta")
        return JsonResponse(
            {
                "detail": "O serviço de IA está indisponível no momento. "
                "Tente novamente mais tarde."
            },
            status=503,
        )

    tempos = resultado["tempos_ms"]
    # Pergunta + origem da resposta (trechos, interpretação, modelos): AKA-24
    registrar_pergunta(request.auth_user.get("sub"), pergunta, idioma, resultado)
    logger.info(
        "Pergunta [%s] respondida em %d ms (busca %d ms, IA %d ms, encontrou=%s)",
        idioma,
        tempos["total"],
        tempos["busca"],
        tempos["ia"],
        resultado["encontrou"],
    )

    return JsonResponse({"pergunta": pergunta, **resultado}, status=200)


@require_http_methods(["GET"])
@require_auth
def idiomas_pergunta_view(request):
    """
    Idiomas que a tela de pergunta pode oferecer, lidos da configuração (AKA-68).
    GET /api/perguntas/idiomas/  ->  {"idiomas": ["pt-BR", "en"], "padrao": "pt-BR"}
    """
    return JsonResponse(
        {"idiomas": list(settings.IDIOMAS_ACEITOS), "padrao": settings.IDIOMA_PADRAO}
    )
