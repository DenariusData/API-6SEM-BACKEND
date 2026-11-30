"""
Confirmação de incidente e comunicação aos titulares (AKA-113, LGPD art. 48,
Resolução CD/ANPD nº 15/2024).

Fluxo:
1. O AKA-78 detecta atividade suspeita e avisa o administrador (alerta).
2. O administrador analisa e, se houve incidente com dados pessoais,
   confirma: o que aconteceu, dados afetados, medidas, recomendações,
   contato e quem foi afetado (todos ou usuários escolhidos).
3. O sistema manda um e-mail individual a cada titular afetado (ninguém vê
   os outros destinatários), grava o incidente e registra no log de
   auditoria INCIDENTE_CONFIRMADO e TITULARES_NOTIFICADOS.
4. A resposta traz o prazo legal para comunicar a ANPD: 3 dias úteis a
   partir da confirmação. A comunicação à ANPD é feita pelo controlador no
   formulário do gov.br, fora do sistema.

O prazo conta sábados e domingos como não úteis; feriados não entram na
conta (o administrador confere o calendário).
"""

import logging
import uuid
from datetime import date, timedelta

from django.conf import settings
from django.core.mail import get_connection, send_mass_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from core_api.models import (
    AbrangenciaIncidente,
    AcaoAuditoria,
    EntidadeAuditoria,
    IncidenteSeguranca,
    LogAuditoria,
)
from core_api.services.auditoria import registrar_acao
from credenciais.models import Usuario

logger = logging.getLogger(__name__)

PRAZO_ANPD_DIAS_UTEIS = 3
CONTATO_MAXIMO = 200
TEXTO_MAXIMO = 4000

RECOMENDACOES_PADRAO = (
    "Troque a sua senha no próximo acesso e desconfie de e-mails ou ligações "
    "que peçam a sua senha ou outros dados em nome da empresa."
)


class DadosInvalidos(ValueError):
    def __init__(self, mensagem, campo=None):
        super().__init__(mensagem)
        self.campo = campo


class AlertaJaConfirmado(ValueError):
    pass


def somar_dias_uteis(inicio: date, dias: int) -> date:
    """Data `dias` dias úteis (segunda a sexta) depois de `inicio`."""
    dia = inicio
    restantes = dias
    while restantes:
        dia += timedelta(days=1)
        if dia.weekday() < 5:
            restantes -= 1
    return dia


def _texto(dados, campo, rotulo, obrigatorio=True, maximo=TEXTO_MAXIMO):
    valor = dados.get(campo)
    if valor is None:
        valor = ""
    if not isinstance(valor, str):
        raise DadosInvalidos(f"{rotulo} inválido.", campo)
    valor = valor.strip()
    if obrigatorio and not valor:
        raise DadosInvalidos(f"Informe {rotulo.lower()}.", campo)
    if len(valor) > maximo:
        raise DadosInvalidos(f"{rotulo} pode ter até {maximo} caracteres.", campo)
    return valor


def _alerta(dados):
    alerta_id = dados.get("alerta_id")
    if alerta_id in (None, ""):
        return None
    if isinstance(alerta_id, bool) or not isinstance(alerta_id, int):
        raise DadosInvalidos("Alerta inválido.", "alerta_id")
    if not LogAuditoria.objects.filter(
        pk=alerta_id, acao=AcaoAuditoria.ALERTA_SEGURANCA
    ).exists():
        raise DadosInvalidos("Alerta de segurança não encontrado.", "alerta_id")
    if IncidenteSeguranca.objects.filter(alerta_log_id=alerta_id).exists():
        raise AlertaJaConfirmado("Este alerta já foi confirmado como incidente.")
    return alerta_id


def _usuarios_selecionados(dados):
    ids = dados.get("usuarios")
    if not isinstance(ids, list) or not ids:
        raise DadosInvalidos("Escolha pelo menos um usuário afetado.", "usuarios")
    try:
        return {uuid.UUID(str(i)) for i in ids}
    except ValueError:
        raise DadosInvalidos("Id de usuário inválido.", "usuarios")


def _destinatarios(abrangencia, selecionados):
    """(id, e-mail) de cada titular a avisar. Só usuários ativos; quem já foi
    excluído não existe mais em credenciais_db e fica de fora sem erro."""
    usuarios = Usuario.objects.using("credenciais_db").filter(ativo=True)
    if abrangencia == AbrangenciaIncidente.SELECIONADOS:
        usuarios = usuarios.filter(id__in=selecionados)
    return list(usuarios.order_by("id").values_list("id", "email"))


def _mensagem(incidente) -> str:
    quando = timezone.localtime(incidente.confirmado_em)
    return "\n".join(
        [
            "Olá,",
            "",
            "Estamos comunicando um incidente de segurança que pode ter afetado "
            "dados pessoais seus no AkaVision, como prevê a Lei Geral de Proteção "
            "de Dados (LGPD, art. 48).",
            "",
            "O que aconteceu:",
            incidente.descricao,
            "",
            "Dados que podem ter sido afetados:",
            incidente.dados_afetados,
            "",
            "O que estamos fazendo:",
            incidente.medidas,
            "",
            "O que você pode fazer:",
            incidente.recomendacoes,
            "",
            f"Incidente confirmado em {quando:%d/%m/%Y às %H:%M} "
            "(horário de Brasília).",
            "",
            "Dúvidas sobre os seus dados:",
            incidente.contato,
            "",
            "Esta é uma mensagem individual: só você recebeu este e-mail.",
        ]
    )


def confirmar(admin_id, dados) -> IncidenteSeguranca:
    """Valida, grava o incidente, avisa cada titular e registra no log."""
    if not isinstance(dados, dict):
        raise DadosInvalidos("Dados de requisição inválidos.")
    alerta_id = _alerta(dados)
    descricao = _texto(dados, "descricao", "O que aconteceu")
    afetados = _texto(dados, "dados_afetados", "Os dados afetados")
    medidas = _texto(dados, "medidas", "As medidas tomadas")
    recomendacoes = (
        _texto(dados, "recomendacoes", "As recomendações", obrigatorio=False)
        or RECOMENDACOES_PADRAO
    )
    contato = _texto(dados, "contato", "O contato para dúvidas", maximo=CONTATO_MAXIMO)
    abrangencia = dados.get("abrangencia")
    if abrangencia not in AbrangenciaIncidente.values:
        raise DadosInvalidos(
            "Escolha se o aviso vai para todos ou para usuários selecionados.",
            "abrangencia",
        )
    selecionados = (
        _usuarios_selecionados(dados)
        if abrangencia == AbrangenciaIncidente.SELECIONADOS
        else set()
    )

    destinatarios = _destinatarios(abrangencia, selecionados)
    if not destinatarios:
        raise DadosInvalidos(
            "Nenhum usuário ativo para avisar entre os escolhidos.", "usuarios"
        )

    hoje = timezone.localdate()
    try:
        incidente = _gravar(
            admin_id,
            alerta_id=alerta_id,
            descricao=descricao,
            dados_afetados=afetados,
            medidas=medidas,
            recomendacoes=recomendacoes,
            contato=contato,
            abrangencia=abrangencia,
            usuarios_notificados=[str(i) for i, _ in destinatarios],
            titulares_notificados=len(destinatarios),
            prazo_anpd=somar_dias_uteis(hoje, PRAZO_ANPD_DIAS_UTEIS),
        )
    except IntegrityError:
        # Dois administradores confirmando o mesmo alerta ao mesmo tempo.
        raise AlertaJaConfirmado("Este alerta já foi confirmado como incidente.")

    _enviar(incidente, destinatarios)
    registrar_acao(
        admin_id,
        AcaoAuditoria.TITULARES_NOTIFICADOS,
        EntidadeAuditoria.INCIDENTE,
        incidente.id,
    )
    return incidente


def _gravar(admin_id, alerta_id, **campos) -> IncidenteSeguranca:
    with transaction.atomic():
        incidente = IncidenteSeguranca.objects.create(
            alerta_log_id=alerta_id, confirmado_por_id=admin_id, **campos
        )
        registrar_acao(
            admin_id,
            AcaoAuditoria.INCIDENTE_CONFIRMADO,
            EntidadeAuditoria.INCIDENTE,
            incidente.id,
        )
    return incidente


def _enviar(incidente, destinatarios) -> None:
    """Um e-mail por titular, todos pela mesma conexão SMTP. Uma falha de envio
    fica no log do servidor; o incidente continua registrado."""
    assunto = "[AkaVision] Comunicado de incidente de segurança com seus dados"
    corpo = _mensagem(incidente)
    mensagens = [
        (assunto, corpo, settings.DEFAULT_FROM_EMAIL, [email])
        for _, email in destinatarios
    ]
    try:
        send_mass_mail(mensagens, connection=get_connection())
    except Exception:  # noqa: BLE001 - o registro do incidente não pode se perder
        logger.exception("Falha ao enviar os e-mails do incidente %s.", incidente.id)


def serializar(incidente) -> dict:
    return {
        "id": incidente.id,
        "alerta_id": incidente.alerta_log_id,
        "descricao": incidente.descricao,
        "dados_afetados": incidente.dados_afetados,
        "medidas": incidente.medidas,
        "recomendacoes": incidente.recomendacoes,
        "contato": incidente.contato,
        "abrangencia": incidente.abrangencia,
        "titulares_notificados": incidente.titulares_notificados,
        "confirmado_por_id": str(incidente.confirmado_por_id),
        "confirmado_em": incidente.confirmado_em.isoformat(),
        "prazo_anpd": incidente.prazo_anpd.isoformat(),
    }


def todos():
    return IncidenteSeguranca.objects.all()
