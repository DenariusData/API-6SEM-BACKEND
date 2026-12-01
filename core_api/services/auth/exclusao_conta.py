"""
Exclusão física da conta (AKA-110, LGPD art. 18, VI).

A linha do usuário em `credenciais_db.usuario` é apagada de verdade
(`.delete()`), não só marcada como inativa. Como o banco de negócio guarda só
o uuid, o que fica lá continua íntegro, mas deixa de identificar alguém:

- **Mantidos:** LogAuditoria, LogAcesso (imutáveis por trigger, AKA-80),
  HistoricoValidacao e documentos. Onde o sistema mostrava o nome, passa a
  mostrar "Usuário removido".
- **Apagados:** as perguntas feitas à IA (o texto pode conter dado pessoal) e
  as permissões de área.
- **Descaracterizado:** o PerfilOperacional fica (documentos apontam para ele),
  mas sem matrícula, cargo e avatar do titular.

A própria exclusão vai para o log de auditoria, só com os ids.

Backup (AKA-119): restaurar um backup antigo traria de volta quem já foi
excluído. Por isso o uuid excluído é gravado, na mesma transação que apaga o
usuário, na tabela `exclusao_titular` do próprio banco de credenciais (só o
uuid e a data). O banco impõe a regra: um trigger recusa a volta desse id e a
função `aplicar_exclusoes_credenciais()` apaga de novo quem voltou numa
restauração completa. O log de auditoria (ação EXCLUIDO) guarda o mesmo id no
banco de negócio, e o comando `python manage.py reaplicar_exclusoes` junta as
duas listas e refaz também a limpeza do banco de negócio.

Limite conhecido: um token já emitido para o usuário excluído continua
válido até expirar (JWT_EXP_MINUTES). As rotas que leem o usuário respondem
404, e o login deixa de funcionar na hora.
"""

from django.db import transaction

from core_api.models import (
    AcaoAuditoria,
    EntidadeAuditoria,
    PerfilOperacional,
    RegistroPergunta,
    UsuarioPermissaoArea,
)
from core_api.services.auditoria import registrar_acao
from credenciais.models import ExclusaoTitular, Usuario

AVATAR_PADRAO = "/avatars/default.png"


class UsuarioNaoEncontrado(Exception):
    pass


class SenhaIncorreta(Exception):
    pass


def _matricula_removida(usuario_id) -> str:
    # Única (a coluna é unique) e sem nada do titular: "REMOVIDO-" + 8 do uuid.
    return f"REMOVIDO-{str(usuario_id).replace('-', '')[:8]}"


def confirmar_senha(usuario_id, senha) -> None:
    """Para a exclusão pelo próprio titular: a senha confirma a intenção."""
    usuario = Usuario.objects.using("credenciais_db").filter(id=usuario_id).first()
    if usuario is None:
        raise UsuarioNaoEncontrado()
    if not isinstance(senha, str) or not usuario.verificar_senha(senha):
        raise SenhaIncorreta()


def excluir_conta(usuario_id, excluido_por_id) -> None:
    """Apaga fisicamente o usuário `usuario_id`. `excluido_por_id` é quem pediu
    (ele mesmo ou um administrador) e vai para o log."""
    usuario = Usuario.objects.using("credenciais_db").filter(id=usuario_id).first()
    if usuario is None:
        raise UsuarioNaoEncontrado()

    # O delete() zera o pk da instância: guarda o id antes.
    alvo = usuario.id
    with (
        transaction.atomic(using="default"),
        transaction.atomic(using="credenciais_db"),
    ):
        descaracterizar_negocio(alvo)
        ExclusaoTitular.objects.using("credenciais_db").get_or_create(usuario_id=alvo)
        usuario.delete(using="credenciais_db")
        registrar_acao(
            excluido_por_id,
            AcaoAuditoria.EXCLUIDO,
            EntidadeAuditoria.USUARIO,
            usuario_id,
        )


def descaracterizar_negocio(usuario_id) -> bool:
    """Parte da exclusão no banco de negócio: apaga as perguntas (e suas
    fontes, em cascata) e as permissões, e tira do perfil o que identifica o
    titular. Devolve True se havia algo a limpar."""
    perguntas, _ = RegistroPergunta.objects.filter(usuario_id=usuario_id).delete()
    permissoes, _ = UsuarioPermissaoArea.objects.filter(usuario_id=usuario_id).delete()
    perfis = (
        PerfilOperacional.objects.filter(usuario_id=usuario_id)
        .exclude(matricula=_matricula_removida(usuario_id))
        .update(
            matricula=_matricula_removida(usuario_id),
            cargo="",
            avatar=AVATAR_PADRAO,
            allowed_menus=[],
        )
    )
    return bool(perguntas or permissoes or perfis)


def reaplicar_exclusao(usuario_id, voltou: bool) -> bool:
    """Apaga de novo um titular já excluído (AKA-119): a linha em credenciais_db,
    se ela voltou com um backup, e a limpeza do banco de negócio. Garante o
    uuid em `exclusao_titular` (uma exclusão antiga, só no log, entra na lista).
    Devolve True se algo foi apagado ou limpo, e só então vai para o log."""
    with (
        transaction.atomic(using="default"),
        transaction.atomic(using="credenciais_db"),
    ):
        ExclusaoTitular.objects.using("credenciais_db").get_or_create(
            usuario_id=usuario_id
        )
        negocio = descaracterizar_negocio(usuario_id)
        if voltou:
            Usuario.objects.using("credenciais_db").filter(id=usuario_id).delete()
        if voltou or negocio:
            registrar_acao(
                None,
                AcaoAuditoria.EXCLUIDO,
                EntidadeAuditoria.USUARIO,
                usuario_id,
                campos=["reaplicado_apos_backup"],
            )
            return True
    return False
