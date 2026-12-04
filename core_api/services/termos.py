"""
Termos e consentimento (AKA-109).

Regras:
- Um termo está pendente para o usuário quando ele ainda não respondeu à
  versão ativa (nova versão = novo registro, então volta a ficar pendente)
  ou quando a última resposta venceu (AKA-117): cada termo tem validade em
  dias, contada da data da resposta.
- Obrigatório só pode ser aceito: recusar um obrigatório é sair do sistema,
  o que o front faz voltando ao login.
- Opcional pode ser aceito, recusado e revogado depois, sem bloquear o acesso.
- Toda resposta é uma linha nova em AceiteTermo (vale a mais recente) e vai
  para o log de auditoria. O cadastro de termo também.
- Prova de consentimento: cada versão de termo tem um hash do conteúdo; cada
  resposta guarda o hash do termo, o hash do conjunto em vigor e o lote das
  respostas dadas juntas. `comprovante` mostra o histórico de um usuário e
  `verificar_integridade` confere se nada foi alterado.
- Versões do documento (AKA-120): o conjunto de termos em vigor é gravado como
  uma versão do documento, com hash, data de vigência e os termos que o
  formam. Cada resposta aponta para a versão que o usuário viu.
"""

import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import (
    DateTimeField,
    DurationField,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    Subquery,
    Value,
)
from django.utils import timezone

from core_api.models import (
    AcaoAuditoria,
    AceiteTermo,
    EntidadeAuditoria,
    Termo,
)
from core_api.models.termo import (
    VALIDADE_MAXIMA_DIAS,
    VALIDADE_PADRAO_DIAS,
    DocumentoTermos,
    DocumentoTermosItem,
    calcular_hash_documento,
)
from core_api.services.auditoria import registrar_acao

TITULO_MAXIMO = 150
VERSAO_MAXIMA = 20


class DadosInvalidos(ValueError):
    def __init__(self, mensagem, campo=None):
        super().__init__(mensagem)
        self.campo = campo


def _ativos():
    return Termo.objects.filter(ativo=True)


def _com_ultima_resposta(qs, usuario_id):
    """Anota a última resposta do usuário, quando foi dada e até quando vale.

    Folha nova (AKA-121): só conta resposta dada ao documento em vigor. Mudou
    qualquer parte, o documento é outro (como uma folha de papel nova) e o
    usuário responde de novo a todos os termos dele; as respostas aos
    documentos anteriores continuam guardadas como prova, mas não valem mais."""
    documento = documento_vigente()
    ultima = AceiteTermo.objects.filter(
        usuario_id=usuario_id,
        termo=OuterRef("pk"),
        documento_id=documento.pk if documento else None,
    )
    um_dia = Value(timedelta(days=1), output_field=DurationField())
    return qs.annotate(
        ultima_resposta=Subquery(ultima.values("aceito")[:1]),
        respondido_em=Subquery(ultima.values("criado_em")[:1]),
    ).annotate(
        valido_ate=ExpressionWrapper(
            F("respondido_em") + F("validade_dias") * um_dia,
            output_field=DateTimeField(),
        )
    )


def _sem_resposta_valida():
    """Nunca respondeu (NULL) ou a resposta já venceu."""
    return Q(ultima_resposta__isnull=True) | Q(valido_ate__lte=timezone.now())


def pendentes(usuario_id):
    """Termos ativos sem resposta válida: não respondidos no documento em
    vigor ou com a última resposta vencida."""
    return _com_ultima_resposta(_ativos(), usuario_id).filter(_sem_resposta_valida())


def vencidos(usuario_id):
    """Termos ativos que o usuário respondeu, mas cuja resposta venceu."""
    return _com_ultima_resposta(_ativos(), usuario_id).filter(
        ultima_resposta__isnull=False, valido_ate__lte=timezone.now()
    )


def registrar_vencidos(usuario_id) -> int:
    """Grava no log um TERMO_VENCIDO por termo vencido (chamado no login)."""
    lista = list(vencidos(usuario_id))
    for termo in lista:
        registrar_acao(
            usuario_id, AcaoAuditoria.TERMO_VENCIDO, EntidadeAuditoria.TERMO, termo.id
        )
    return len(lista)


def tem_obrigatorio_pendente(usuario_id) -> bool:
    """Obrigatório sem resposta, com resposta vencida OU cuja última resposta
    não foi de aceite."""
    return (
        _com_ultima_resposta(_ativos().filter(obrigatorio=True), usuario_id)
        # exclude(ultima_resposta=True) deixaria de fora o NULL (sem resposta).
        .filter(_sem_resposta_valida() | Q(ultima_resposta=False))
        .exists()
    )


def do_usuario(usuario_id):
    """Termos ativos com a situação do usuário (para a tela Meus dados)."""
    return _com_ultima_resposta(_ativos(), usuario_id)


def serializar(termo, com_resposta=False) -> dict:
    item = {
        "id": termo.id,
        "titulo": termo.titulo,
        "texto": termo.texto,
        "versao": termo.versao,
        "obrigatorio": termo.obrigatorio,
        "validade_dias": termo.validade_dias,
        "ativo": termo.ativo,
        "hash_conteudo": termo.hash_conteudo,
        "criado_em": termo.criado_em.isoformat(),
    }
    # Pendentes e "Meus dados" vêm anotados com a última resposta: o front
    # mostra até quando ela vale e avisa quando a pendência é de renovação.
    if hasattr(termo, "respondido_em"):
        respondido = termo.respondido_em
        valido_ate = getattr(termo, "valido_ate", None)
        item["respondido_em"] = respondido.isoformat() if respondido else None
        item["valido_ate"] = valido_ate.isoformat() if valido_ate else None
        item["vencido"] = bool(valido_ate and valido_ate <= timezone.now())
    if com_resposta:
        item["aceito"] = getattr(termo, "ultima_resposta", None)
    return item


def documento_vigente(criado_por_id=None):
    """A versão do documento em vigor agora (o conjunto de termos ativos).
    Se o conjunto mudou desde a última versão, grava uma versão nova; o mesmo
    conjunto nunca gera duas versões. Sem termo ativo, não há documento."""
    ativos = list(_ativos())
    if not ativos:
        return None
    hash_ = calcular_hash_documento(t.hash_conteudo for t in ativos)
    documento = DocumentoTermos.objects.filter(hash=hash_).first()
    if documento is not None:
        return documento
    try:
        with transaction.atomic():
            documento = DocumentoTermos.objects.create(
                hash=hash_, criado_por_id=criado_por_id
            )
            DocumentoTermosItem.objects.bulk_create(
                [DocumentoTermosItem(documento=documento, termo=t) for t in ativos]
            )
    except IntegrityError:
        # Outra requisição gravou o mesmo conjunto ao mesmo tempo.
        documento = DocumentoTermos.objects.get(hash=hash_)
    return documento


def serializar_documento(documento) -> dict | None:
    if documento is None:
        return None
    termos_do_documento = sorted(
        documento.termos.all(), key=lambda t: (not t.obrigatorio, t.titulo.casefold())
    )
    return {
        "id": documento.id,
        "hash": documento.hash,
        "vigente_desde": documento.vigente_desde.isoformat(),
        "termos": [
            {
                "id": t.id,
                "titulo": t.titulo,
                "versao": t.versao,
                "obrigatorio": t.obrigatorio,
                "hash": t.hash_conteudo,
            }
            for t in termos_do_documento
        ],
    }


def documentos():
    """Para o administrador: todas as versões do documento, da mais nova."""
    return DocumentoTermos.objects.prefetch_related("termos").order_by(
        "-vigente_desde", "-id"
    )


def responder(usuario_id, respostas) -> list:
    """Grava as respostas [{termo_id, aceito}] do usuário. Obrigatório só pode
    ser aceito. Devolve os termos ainda pendentes."""
    if not isinstance(respostas, list) or not respostas:
        raise DadosInvalidos("Envie as respostas aos termos.", "respostas")
    ativos = {t.id: t for t in _ativos()}
    validas = []
    for resposta in respostas:
        if not isinstance(resposta, dict):
            raise DadosInvalidos("Resposta inválida.", "respostas")
        termo = ativos.get(resposta.get("termo_id"))
        aceito = resposta.get("aceito")
        if termo is None:
            raise DadosInvalidos("Termo inexistente ou fora de vigor.", "termo_id")
        if not isinstance(aceito, bool):
            raise DadosInvalidos("Informe se o termo foi aceito.", "aceito")
        if termo.obrigatorio and not aceito:
            raise DadosInvalidos(
                f'O termo "{termo.titulo}" é obrigatório para usar o sistema.', "aceito"
            )
        validas.append((termo, aceito))

    # O documento que o usuário viu é o conjunto de termos em vigor agora
    # (AKA-120: gravado como versão do documento); as respostas desta tela
    # entram no mesmo lote.
    lote_id = uuid.uuid4()
    with transaction.atomic():
        documento = documento_vigente()
        hash_documento = documento.hash
        for termo, aceito in validas:
            AceiteTermo.objects.create(
                usuario_id=usuario_id,
                termo=termo,
                versao=termo.versao,
                aceito=aceito,
                hash_termo=termo.hash_conteudo,
                hash_documento=hash_documento,
                lote_id=lote_id,
                documento=documento,
            )
            registrar_acao(
                usuario_id,
                AcaoAuditoria.TERMO_ACEITO if aceito else AcaoAuditoria.TERMO_RECUSADO,
                EntidadeAuditoria.TERMO,
                termo.id,
            )
    return list(pendentes(usuario_id))


def cadastrar(admin_id, dados) -> Termo:
    """Cadastra um termo. Se já houver termo ativo com o mesmo título, ele vira
    a versão anterior (inativa) e o novo passa a valer: todos respondem de novo."""
    if not isinstance(dados, dict):
        raise DadosInvalidos("Dados de requisição inválidos.")
    titulo = (dados.get("titulo") or "").strip()
    texto = (dados.get("texto") or "").strip()
    versao = (dados.get("versao") or "").strip()
    obrigatorio = dados.get("obrigatorio", True)
    validade = dados.get("validade_dias", VALIDADE_PADRAO_DIAS)
    if not titulo or len(titulo) > TITULO_MAXIMO:
        raise DadosInvalidos(
            f"Informe o título (até {TITULO_MAXIMO} caracteres).", "titulo"
        )
    if not texto:
        raise DadosInvalidos("Informe o texto do termo.", "texto")
    if not versao or len(versao) > VERSAO_MAXIMA:
        raise DadosInvalidos(
            f"Informe a versão (até {VERSAO_MAXIMA} caracteres).", "versao"
        )
    if not isinstance(obrigatorio, bool):
        raise DadosInvalidos("Informe se o termo é obrigatório.", "obrigatorio")
    if (
        isinstance(validade, bool)
        or not isinstance(validade, int)
        or not 1 <= validade <= VALIDADE_MAXIMA_DIAS
    ):
        raise DadosInvalidos(
            f"Informe a validade em dias (de 1 a {VALIDADE_MAXIMA_DIAS}).",
            "validade_dias",
        )

    with transaction.atomic():
        anteriores = _ativos().filter(titulo__iexact=titulo)
        if anteriores.filter(versao=versao).exists():
            raise DadosInvalidos("Já existe este termo nesta versão.", "versao")
        anteriores.update(ativo=False)
        termo = Termo.objects.create(
            titulo=titulo,
            texto=texto,
            versao=versao,
            obrigatorio=obrigatorio,
            validade_dias=validade,
            ativo=True,
            criado_por_id=admin_id,
        )
        registrar_acao(
            admin_id, AcaoAuditoria.CRIADO, EntidadeAuditoria.TERMO, termo.id
        )
        # AKA-120: o conjunto em vigor mudou, então há uma versão nova do
        # documento, com hash novo.
        documento_vigente(criado_por_id=admin_id)
    return termo


def todos():
    """Para o administrador: todos os termos, vigentes primeiro."""
    return Termo.objects.order_by("-ativo", "titulo", "-criado_em")


def comprovante(usuario_id, termo_id=None) -> list:
    """Histórico de respostas de um usuário, da mais antiga para a mais nova,
    para provar o que ele aceitou ou recusou, em que data e diante de qual
    versão (hash). `integro` diz se o termo ainda tem o conteúdo que gerou o
    hash gravado na resposta; `vigente` marca a resposta mais recente de cada
    termo, contando todas as versões do mesmo título como o mesmo termo."""
    respostas = (
        AceiteTermo.objects.filter(usuario_id=usuario_id)
        .select_related("termo", "documento")
        .prefetch_related("documento__termos")
    )
    if termo_id is not None:
        respostas = respostas.filter(termo_id=termo_id)
    respostas = list(respostas.order_by("criado_em", "id"))
    mais_recente = {}
    for resposta in respostas:
        mais_recente[resposta.termo.titulo.casefold()] = resposta.id
    return [
        {
            "termo_id": r.termo_id,
            "titulo": r.termo.titulo,
            "versao": r.versao,
            "aceito": r.aceito,
            "respondido_em": r.criado_em.isoformat(),
            "hash_termo": r.hash_termo,
            "hash_documento": r.hash_documento,
            "lote_id": str(r.lote_id),
            "documento": serializar_documento(r.documento),
            "vigente": mais_recente[r.termo.titulo.casefold()] == r.id,
            "integro": r.termo.integro and r.hash_termo == r.termo.hash_conteudo,
        }
        for r in respostas
    ]


def verificar_integridade() -> list:
    """Confere todos os termos e respostas e devolve os problemas encontrados
    (lista vazia = nada foi alterado):
    - termo cujo conteúdo de hoje não dá mais o hash gravado;
    - resposta cujo hash não é o do termo a que ela aponta;
    - versão do documento cujo hash não é o recalculado a partir dos termos;
    - resposta que não bate com o documento a que aponta (hash diferente ou
      termo que não faz parte dele)."""
    problemas = []
    for termo in Termo.objects.all():
        if not termo.integro:
            problemas.append(
                f'Termo {termo.id} "{termo.titulo}" v{termo.versao}: o conteúdo '
                "não bate com o hash gravado."
            )
    for resposta in AceiteTermo.objects.select_related("termo"):
        if resposta.hash_termo != resposta.termo.hash_conteudo:
            problemas.append(
                f"Resposta {resposta.id} (usuário {resposta.usuario_id}): o hash "
                f'não é o do termo "{resposta.termo.titulo}" v{resposta.versao}.'
            )
    membros = {}
    for documento in DocumentoTermos.objects.prefetch_related("termos"):
        termos_do_documento = list(documento.termos.all())
        membros[documento.id] = {t.id for t in termos_do_documento}
        recalculado = calcular_hash_documento(
            t.hash_conteudo for t in termos_do_documento
        )
        if recalculado != documento.hash:
            problemas.append(
                f"Documento {documento.id}: o hash não bate com os termos que o formam."
            )
    for resposta in AceiteTermo.objects.exclude(documento=None).select_related(
        "documento"
    ):
        if resposta.hash_documento != resposta.documento.hash:
            problemas.append(
                f"Resposta {resposta.id}: o hash do documento não é o da versão "
                f"{resposta.documento_id} a que ela aponta."
            )
        elif resposta.termo_id not in membros.get(resposta.documento_id, set()):
            problemas.append(
                f"Resposta {resposta.id}: o termo {resposta.termo_id} não faz "
                f"parte do documento {resposta.documento_id}."
            )
    return problemas
