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
excluído. Por isso o id excluído fica registrado em dois lugares, só o uuid:
o próprio log de auditoria (ação EXCLUIDO, entidade USUARIO) e, se
`EXCLUSOES_ARQUIVO` estiver configurado, uma linha num arquivo guardado fora
dos backups dos bancos. Depois de restaurar um backup, o comando
`python manage.py reaplicar_exclusoes` apaga de novo todos esses ids.

Limite conhecido: um token já emitido para o usuário excluído continua
válido até expirar (JWT_EXP_MINUTES). As rotas que leem o usuário respondem
404, e o login deixa de funcionar na hora.
"""

import logging
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core_api.models import (
    AcaoAuditoria,
    EntidadeAuditoria,
    PerfilOperacional,
    RegistroPergunta,
    UsuarioPermissaoArea,
)
from core_api.services.auditoria import registrar_acao
from credenciais.models import Usuario

AVATAR_PADRAO = "/avatars/default.png"

logger = logging.getLogger(__name__)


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
        usuario.delete(using="credenciais_db")
        registrar_acao(
            excluido_por_id,
            AcaoAuditoria.EXCLUIDO,
            EntidadeAuditoria.USUARIO,
            usuario_id,
        )
    anotar_exclusao(alvo)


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


def anotar_exclusao(usuario_id) -> None:
    """Acrescenta o uuid excluído ao arquivo de exclusões (AKA-119), se
    configurado. O arquivo fica fora dos backups dos bancos: se os dois forem
    restaurados, o log também volta no tempo, mas o arquivo não. Só o uuid e a
    data: nada que identifique a pessoa."""
    caminho = (getattr(settings, "EXCLUSOES_ARQUIVO", "") or "").strip()
    if not caminho:
        return
    try:
        with Path(caminho).open("a", encoding="utf-8") as arquivo:
            arquivo.write(f"{usuario_id};{timezone.now().isoformat()}\n")
    except OSError:
        # A exclusão já aconteceu; o log de auditoria também guarda o id.
        logger.exception("Não foi possível anotar a exclusão em %s.", caminho)
