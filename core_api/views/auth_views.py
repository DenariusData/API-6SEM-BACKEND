"""
Views de Autenticacao SSO e Gestao de Usuarios da API.
"""

import json

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core_api.services import termos
from core_api.services.auth import dados_pessoais, exclusao_conta, exportacao_dados
from core_api.services.auth.autenticacao import (
    ERRO_USUARIO_BLOQUEADO,
    AuthService,
    CadastroInvalido,
)
from core_api.utils.jwt_auth import (
    generate_token,
    require_auth,
    require_role,
    sem_exigir_termos,
)
from credenciais.models import Usuario

UNIFIED_AUTH_ERROR_MSG = (
    "Usuário e/ou senha inválidos. Por favor, verifique suas credenciais de acesso."
)
BLOQUEADO_MSG = (
    "Conta temporariamente bloqueada por excesso de tentativas de login. "
    "Tente novamente mais tarde."
)


@csrf_exempt
@require_http_methods(["POST"])
def login_view(request):
    """
    Endpoint de Login SSO corporativo.
    POST /api/auth/login/
    """
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"detail": UNIFIED_AUTH_ERROR_MSG},
            status=401,
        )

    email = data.get("email", "")
    password = data.get("password", "")

    if not email or not password:
        return JsonResponse(
            {"detail": UNIFIED_AUTH_ERROR_MSG},
            status=401,
        )

    user, erro = AuthService.authenticate(email, password)

    if not user:
        # Por razoes de seguranca, a mensagem generica nao revela se o
        # e-mail existe ou se apenas a senha foi errada. O unico caso em
        # que damos um retorno diferente e o de conta bloqueada, que ja e
        # informacao segura de se revelar (nao indica se a senha estava
        # certa) e ajuda o usuario a entender o que fazer.
        if erro == ERRO_USUARIO_BLOQUEADO:
            return JsonResponse({"detail": BLOQUEADO_MSG}, status=423)
        return JsonResponse(
            {"detail": UNIFIED_AUTH_ERROR_MSG},
            status=401,
        )

    token = generate_token(user)
    # AKA-109: o front só mostra a tela de termos se houver pendência.
    # AKA-117: resposta vencida também é pendência, e fica registrada no log.
    termos.registrar_vencidos(user["id"])
    user["termos_pendentes"] = termos.pendentes(user["id"]).exists()

    return JsonResponse(
        {
            "message": "Autenticação efetuada com sucesso!",
            "user": user,
            "token": token,
            "termos_pendentes": user["termos_pendentes"],
        },
        status=200,
    )


def _erro(detalhe, status, campo=None):
    corpo = {"detail": detalhe}
    if campo:
        corpo["field"] = campo
    return JsonResponse(corpo, status=status)


def _json_objeto(request):
    """Corpo JSON que seja um objeto, ou None."""
    try:
        dados = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return dados if isinstance(dados, dict) else None


@csrf_exempt
@require_http_methods(["GET", "PATCH", "DELETE"])
@require_auth
@sem_exigir_termos
def profile_view(request):
    """
    GET   /api/auth/me/  dados do perfil logado (inclui `email_pendente`).
    PATCH /api/auth/me/  {"nome", "email"}, ambos opcionais (S2-49).

    A identidade vem do token (request.auth_user['sub']), nunca de um
    parametro de URL ou do corpo -- antes, ?user_id=<qualquer-id> permitia
    consultar o perfil de QUALQUER usuario sem nenhuma autenticacao. No PATCH
    qualquer outra chave do corpo (papel, ativo, id...) e ignorada.

    PATCH: 200 · 400 campo invalido ou nada para alterar · 404 · 409 e-mail
    em uso · 429 mais de 1 link por minuto. Trocar o e-mail so grava
    `email_pendente` e envia o link; o e-mail muda em
    POST /api/auth/confirmar-email/.
    """
    if request.method == "PATCH":
        return _alterar_dados_pessoais(request)
    if request.method == "DELETE":
        return _excluir_propria_conta(request)

    user = AuthService.find_by_id(request.auth_user["sub"])
    if user:
        return JsonResponse({"user": user}, status=200)
    return JsonResponse({"detail": "Usuário não encontrado."}, status=404)


def _excluir_propria_conta(request):
    """DELETE /api/auth/me/ {"senha"} (AKA-110): o titular apaga a própria
    conta. A senha confirma a intenção. 204 · 400 sem senha · 403 senha errada
    · 404."""
    dados = _json_objeto(request) or {}
    senha = dados.get("senha")
    if not isinstance(senha, str) or not senha:
        return _erro("Informe a senha para confirmar a exclusão.", 400, "senha")
    usuario_id = request.auth_user["sub"]
    try:
        exclusao_conta.confirmar_senha(usuario_id, senha)
        exclusao_conta.excluir_conta(usuario_id, usuario_id)
    except exclusao_conta.SenhaIncorreta:
        return _erro("Senha incorreta.", 403, "senha")
    except (exclusao_conta.UsuarioNaoEncontrado, ValueError):
        return _erro("Usuário não encontrado.", 404)
    return HttpResponse(status=204)


@csrf_exempt
@require_http_methods(["DELETE"])
@require_role("ADMINISTRADOR")
def user_detail_view(request, usuario_id):
    """DELETE /api/auth/users/<id>/ (AKA-110): o administrador apaga a conta de
    outro usuário. 204 · 400 a própria conta · 404."""
    admin_id = request.auth_user["sub"]
    if str(usuario_id) == str(admin_id):
        return _erro(
            "Use a opção Excluir minha conta em Meus dados para apagar a sua conta.",
            400,
        )
    try:
        exclusao_conta.excluir_conta(usuario_id, admin_id)
    except exclusao_conta.UsuarioNaoEncontrado:
        return _erro("Usuário não encontrado.", 404)
    return HttpResponse(status=204)


def _alterar_dados_pessoais(request):
    dados = _json_objeto(request)
    if dados is None:
        return _erro("Dados de requisição inválidos.", 400)
    try:
        dados_pessoais.atualizar(request.auth_user["sub"], dados)
    except dados_pessoais.DadosInvalidos as e:
        return _erro(str(e), 400, e.campo)
    except dados_pessoais.EmailEmUso as e:
        return _erro(str(e), 409, "email")
    except dados_pessoais.MuitosPedidos as e:
        resposta = _erro(str(e), 429, "email")
        resposta["Retry-After"] = str(e.segundos)
        return resposta
    except (Usuario.DoesNotExist, ValueError):
        return _erro("Usuário não encontrado.", 404)

    corpo = {
        "message": "Dados atualizados.",
        "user": AuthService.find_by_id(request.auth_user["sub"]),
    }
    if corpo["user"]["email_pendente"]:
        corpo["message"] = (
            "Dados atualizados. Enviamos um link de confirmação para o novo "
            "e-mail; ele só vale depois de confirmado."
        )
    return JsonResponse(corpo, status=200)


@csrf_exempt
@require_http_methods(["GET"])
@require_auth
@sem_exigir_termos
def exportar_dados_view(request):
    """
    GET /api/auth/me/exportar/?formato=json|pdf  (AKA-75, LGPD art. 18)

    Baixa a copia dos dados pessoais do proprio usuario. A identidade vem do
    token, nunca da URL: nao ha como pedir os dados de outra pessoa.
    200 arquivo (attachment) · 400 formato invalido · 401 sem token ·
    404 usuario nao encontrado · 429 mais de 1 exportacao por minuto ou mais
    de 5 no dia (Retry-After ate a meia-noite de Brasilia, AKA-76).
    """
    try:
        arquivo = exportacao_dados.exportar(
            request.auth_user["sub"], request.GET.get("formato")
        )
    except exportacao_dados.FormatoInvalido as e:
        return _erro(str(e), 400, "formato")
    except exportacao_dados.MuitosPedidos as e:
        resposta = _erro(str(e), 429)
        resposta["Retry-After"] = str(e.segundos)
        return resposta
    except (Usuario.DoesNotExist, ValueError):
        return _erro("Usuário não encontrado.", 404)

    resposta = HttpResponse(arquivo.conteudo, content_type=arquivo.content_type)
    resposta["Content-Disposition"] = f'attachment; filename="{arquivo.nome}"'
    # Dado pessoal: nao pode ficar guardado em cache de navegador ou proxy.
    resposta["Cache-Control"] = "no-store"
    return resposta


@csrf_exempt
@require_http_methods(["POST"])
def confirmar_email_view(request):
    """
    POST /api/auth/confirmar-email/ {"token"}

    Sem JWT de proposito: quem clica no link do e-mail pode nao estar logado
    neste navegador. O token (256 bits, uso unico, 24 h) e a credencial.
    400 token invalido ou expirado · 409 e-mail ocupado nesse meio tempo.
    """
    dados = _json_objeto(request)
    if dados is None:
        return _erro("Dados de requisição inválidos.", 400)
    try:
        dados_pessoais.confirmar_email(dados.get("token"))
    except dados_pessoais.TokenInvalido as e:
        return _erro(str(e), 400, "token")
    except dados_pessoais.EmailEmUso as e:
        return _erro(str(e), 409, "email")
    return JsonResponse({"message": "E-mail confirmado."}, status=200)


@csrf_exempt
@require_http_methods(["POST"])
@require_auth
def reenviar_confirmacao_view(request):
    """
    POST /api/auth/reenviar-confirmacao/  (botao "Reenviar link", AKA-56)

    Gera token novo (o anterior deixa de valer) e reenvia o link.
    400 sem e-mail pendente · 429 mais de 1 pedido por minuto.
    """
    try:
        enviada = dados_pessoais.reenviar_confirmacao(request.auth_user["sub"])
    except dados_pessoais.SemEmailPendente as e:
        return _erro(str(e), 400)
    except dados_pessoais.MuitosPedidos as e:
        resposta = _erro(str(e), 429)
        resposta["Retry-After"] = str(e.segundos)
        return resposta
    except (Usuario.DoesNotExist, ValueError):
        return _erro("Usuário não encontrado.", 404)
    if not enviada:
        return _erro("Não foi possível enviar o e-mail agora. Tente novamente.", 502)
    return JsonResponse({"message": "Link de confirmação reenviado."}, status=200)


@csrf_exempt
@require_http_methods(["GET", "POST"])
@require_role("ADMINISTRADOR")
def user_management_view(request):
    """
    Endpoint de Gestao de Usuarios (Acessivel apenas para Administrador).
    GET /api/auth/users/ - Lista usuarios
    POST /api/auth/users/ - Cadastra novo usuario
    """
    if request.method == "GET":
        users = AuthService.get_all_users()
        return JsonResponse({"users": users, "count": len(users)}, status=200)

    elif request.method == "POST":
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse(
                {"detail": "Dados de requisição inválidos."},
                status=400,
            )

        if not data.get("email") or not data.get("name"):
            return JsonResponse(
                {"detail": "Campos obrigatórios (email, nome) ausentes."},
                status=400,
            )

        try:
            new_user = AuthService.create_user(data)
        except CadastroInvalido as e:
            return JsonResponse({"detail": str(e)}, status=400)
        return JsonResponse(
            {
                "message": "Usuário cadastrado com sucesso!",
                "user": new_user,
            },
            status=201,
        )
