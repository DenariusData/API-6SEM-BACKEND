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
from core_api.services.rag.question_language import detect_question_language
from core_api.services.rag.registro import registrar_pergunta
from core_api.utils.jwt_auth import require_auth

logger = logging.getLogger(__name__)

TAMANHO_MAXIMO_PERGUNTA = 1000
# Valor do campo "idioma" que pede para identificar o idioma da pergunta (AKA-67).
AUTOMATIC_LANGUAGE = "auto"


@csrf_exempt
@require_http_methods(["POST"])
@require_auth
def pergunta_view(request):
    """
    Endpoint da tela de pergunta.
    POST /api/perguntas/  {"pergunta": "...", "idioma": "pt-BR" | "en" | "auto"}
    Com "auto", a resposta vem no idioma da pergunta (AKA-67).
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

    idiomas_aceitos = getattr(settings, "IDIOMAS_ACEITOS", ["pt-BR", "en"])
    idioma_padrao = getattr(settings, "IDIOMA_PADRAO", "pt-BR")

    idioma = data.get("idioma")
    if idioma is None:
        idioma = idioma_padrao
    elif idioma == AUTOMATIC_LANGUAGE:
        idioma = detect_question_language(pergunta, default=idioma_padrao)
    elif idioma not in idiomas_aceitos:
        aceitos = ", ".join([*idiomas_aceitos, AUTOMATIC_LANGUAGE])
        detalhe = f"Idioma inválido. Idiomas aceitos: {aceitos}."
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
