"""
Versões do documento de termos: dados que já existem e trava no banco
(AKA-120).

1. Cria a versão do documento em vigor hoje (o conjunto de termos ativos).
2. Liga as respostas que já existem ao documento que o usuário viu, quando dá
   para provar: a resposta guardou o hash do conjunto (PR #77). O documento é
   remontado pela data da resposta (a versão mais recente de cada termo até
   aquele momento) e só é ligado se o hash remontado for igual ao gravado.
   Resposta sem hash do conjunto (anterior ao #77) ou cujo hash não bate fica
   sem documento: não se inventa prova.
3. Trava documento e itens: o banco recusa alterar ou apagar, como já faz com
   os termos e as respostas (0020).

O trigger que trava as respostas (0020) é desligado só durante o passo 2,
dentro desta migration, porque ligar a resposta ao documento é um UPDATE.

O cálculo do hash fica copiado aqui, congelado, como na 0019.
"""

import hashlib
import importlib

from django.db import migrations

MENSAGEM = (
    "A versão do documento de termos é só de inclusão: não pode ser alterada "
    "nem apagada (AKA-120)."
)

POSTGRES_CRIAR = [
    f"""
    CREATE OR REPLACE FUNCTION fn_documento_termos_imutavel() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '{MENSAGEM}'
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$ LANGUAGE plpgsql;
    """,
    """
    DROP TRIGGER IF EXISTS trg_documento_termos_imutavel ON documento_termos;
    CREATE TRIGGER trg_documento_termos_imutavel
        BEFORE UPDATE OR DELETE ON documento_termos
        FOR EACH ROW EXECUTE FUNCTION fn_documento_termos_imutavel();
    """,
    """
    DROP TRIGGER IF EXISTS trg_documento_termos_item_imutavel
        ON documento_termos_item;
    CREATE TRIGGER trg_documento_termos_item_imutavel
        BEFORE UPDATE OR DELETE ON documento_termos_item
        FOR EACH ROW EXECUTE FUNCTION fn_documento_termos_imutavel();
    """,
]
POSTGRES_REMOVER = [
    "DROP TRIGGER IF EXISTS trg_documento_termos_imutavel ON documento_termos;",
    "DROP TRIGGER IF EXISTS trg_documento_termos_item_imutavel "
    "ON documento_termos_item;",
    "DROP FUNCTION IF EXISTS fn_documento_termos_imutavel();",
]

SQLITE_REMOVER = [
    "DROP TRIGGER IF EXISTS trg_documento_termos_imutavel_update;",
    "DROP TRIGGER IF EXISTS trg_documento_termos_imutavel_delete;",
    "DROP TRIGGER IF EXISTS trg_documento_termos_item_imutavel_update;",
    "DROP TRIGGER IF EXISTS trg_documento_termos_item_imutavel_delete;",
]
SQLITE_CRIAR = SQLITE_REMOVER + [
    f"""
    CREATE TRIGGER trg_{tabela}_imutavel_{operacao.lower()}
        BEFORE {operacao} ON {tabela}
        BEGIN SELECT RAISE(ABORT, '{MENSAGEM}'); END;
    """
    for tabela in ("documento_termos", "documento_termos_item")
    for operacao in ("UPDATE", "DELETE")
]


def _hash_documento(hashes) -> str:
    return hashlib.sha256("\n".join(sorted(hashes)).encode("utf-8")).hexdigest()


def _executar(schema_editor, por_banco):
    for sql in por_banco.get(schema_editor.connection.vendor, []):
        schema_editor.execute(sql, None)


def _vigentes_em(termos, momento):
    """A versão mais recente de cada termo (pelo título) até `momento`."""
    por_titulo = {}
    for termo in termos:
        if termo.criado_em > momento:
            continue
        chave = termo.titulo.casefold()
        atual = por_titulo.get(chave)
        if atual is None or (termo.criado_em, termo.id) > (atual.criado_em, atual.id):
            por_titulo[chave] = termo
    return list(por_titulo.values())


def _documento(apps, membros, criado_por_id=None):
    DocumentoTermos = apps.get_model("core_api", "DocumentoTermos")
    DocumentoTermosItem = apps.get_model("core_api", "DocumentoTermosItem")
    hash_ = _hash_documento(t.hash_conteudo for t in membros)
    documento = DocumentoTermos.objects.filter(hash=hash_).first()
    if documento is None:
        documento = DocumentoTermos.objects.create(
            hash=hash_, criado_por_id=criado_por_id
        )
        # Passou a valer quando entrou o termo mais novo do conjunto.
        DocumentoTermos.objects.filter(pk=documento.pk).update(
            vigente_desde=max(t.criado_em for t in membros)
        )
        DocumentoTermosItem.objects.bulk_create(
            [DocumentoTermosItem(documento=documento, termo=t) for t in membros]
        )
    return documento


def _desligar_trava_das_respostas(schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        # As FKs dos documentos recém-criados são conferidas no fim da
        # transação; o Postgres não deixa ALTER TABLE com essa conferência
        # pendente, então ela é feita agora.
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE;")
        schema_editor.execute(
            "ALTER TABLE aceite_termo DISABLE TRIGGER trg_aceite_termo_imutavel;"
        )
    elif schema_editor.connection.vendor == "sqlite":
        for sql in _travas_0020().SQLITE_REMOVER:
            if "aceite_termo" in sql:
                schema_editor.execute(sql, None)


def _religar_trava_das_respostas(schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "ALTER TABLE aceite_termo ENABLE TRIGGER trg_aceite_termo_imutavel;"
        )
    elif schema_editor.connection.vendor == "sqlite":
        for sql in _travas_0020().SQLITE_CRIAR:
            if "ON aceite_termo" in sql:
                schema_editor.execute(sql, None)


def _travas_0020():
    return importlib.import_module("core_api.migrations.0020_termos_prova_imutavel")


def preencher(apps, schema_editor):
    Termo = apps.get_model("core_api", "Termo")
    AceiteTermo = apps.get_model("core_api", "AceiteTermo")
    termos = list(Termo.objects.all())

    ativos = [t for t in termos if t.ativo]
    if ativos:
        _documento(apps, ativos)

    ligacoes = {}  # documento_id -> ids das respostas
    hashes = (
        AceiteTermo.objects.exclude(hash_documento="")
        .values_list("hash_documento", flat=True)
        .distinct()
    )
    for hash_gravado in hashes:
        respostas = AceiteTermo.objects.filter(hash_documento=hash_gravado)
        primeira = respostas.order_by("criado_em").first()
        membros = _vigentes_em(termos, primeira.criado_em)
        if not membros or _hash_documento(m.hash_conteudo for m in membros) != (
            hash_gravado
        ):
            continue  # não dá para provar qual era o documento: fica sem
        documento = _documento(apps, membros)
        ligacoes.setdefault(documento.pk, []).extend(
            respostas.values_list("pk", flat=True)
        )

    if not ligacoes:
        return
    _desligar_trava_das_respostas(schema_editor)
    try:
        for documento_id, ids in ligacoes.items():
            AceiteTermo.objects.filter(pk__in=ids).update(documento_id=documento_id)
    finally:
        _religar_trava_das_respostas(schema_editor)


def criar_triggers(apps, schema_editor):
    _executar(schema_editor, {"postgresql": POSTGRES_CRIAR, "sqlite": SQLITE_CRIAR})


def remover_triggers(apps, schema_editor):
    _executar(
        schema_editor, {"postgresql": POSTGRES_REMOVER, "sqlite": SQLITE_REMOVER}
    )


class Migration(migrations.Migration):

    dependencies = [
        ("core_api", "0021_documento_termos"),
    ]

    operations = [
        migrations.RunPython(preencher, migrations.RunPython.noop),
        migrations.RunPython(criar_triggers, remover_triggers),
    ]
