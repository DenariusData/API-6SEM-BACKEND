"""
Termos e respostas só de inclusão, direto no banco (AKA-109).

Prova de consentimento só vale se ninguém puder mexer nela depois:

- aceite_termo: BEFORE UPDATE OR DELETE recusa qualquer alteração ou exclusão
  de uma resposta (aceitou, recusou, data, hashes).
- termo: BEFORE UPDATE recusa mudar título, versão, texto, obrigatório,
  validade ou hash (só `ativo` e `criado_por_id` podem mudar: nova versão
  desativa a anterior). BEFORE DELETE recusa apagar o termo.

Vale para o ORM, o admin, o shell e SQL direto. TRUNCATE não é bloqueado de
propósito, como nos logs (0010): o TransactionTestCase limpa as tabelas assim.
Em produção, o usuário da aplicação não deve ser dono das tabelas.
"""

from django.db import migrations

MENSAGEM_ACEITE = (
    "A resposta aos termos é só de inclusão: não pode ser alterada nem apagada "
    "(AKA-109)."
)
MENSAGEM_TERMO = (
    "O conteúdo do termo não pode ser alterado nem apagado: cadastre uma nova "
    "versão (AKA-109)."
)

POSTGRES_CRIAR = [
    f"""
    CREATE OR REPLACE FUNCTION fn_aceite_termo_imutavel() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '{MENSAGEM_ACEITE}'
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$ LANGUAGE plpgsql;
    """,
    """
    DROP TRIGGER IF EXISTS trg_aceite_termo_imutavel ON aceite_termo;
    CREATE TRIGGER trg_aceite_termo_imutavel
        BEFORE UPDATE OR DELETE ON aceite_termo
        FOR EACH ROW EXECUTE FUNCTION fn_aceite_termo_imutavel();
    """,
    f"""
    CREATE OR REPLACE FUNCTION fn_termo_imutavel() RETURNS trigger AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION '{MENSAGEM_TERMO}'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.titulo IS DISTINCT FROM OLD.titulo
           OR NEW.versao IS DISTINCT FROM OLD.versao
           OR NEW.texto IS DISTINCT FROM OLD.texto
           OR NEW.obrigatorio IS DISTINCT FROM OLD.obrigatorio
           OR NEW.validade_dias IS DISTINCT FROM OLD.validade_dias
           OR NEW.hash_conteudo IS DISTINCT FROM OLD.hash_conteudo THEN
            RAISE EXCEPTION '{MENSAGEM_TERMO}'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    """
    DROP TRIGGER IF EXISTS trg_termo_imutavel ON termo;
    CREATE TRIGGER trg_termo_imutavel
        BEFORE UPDATE OR DELETE ON termo
        FOR EACH ROW EXECUTE FUNCTION fn_termo_imutavel();
    """,
]

POSTGRES_REMOVER = [
    "DROP TRIGGER IF EXISTS trg_aceite_termo_imutavel ON aceite_termo;",
    "DROP TRIGGER IF EXISTS trg_termo_imutavel ON termo;",
    "DROP FUNCTION IF EXISTS fn_aceite_termo_imutavel();",
    "DROP FUNCTION IF EXISTS fn_termo_imutavel();",
]

# SQLite (dev local opcional): mesmo efeito para as respostas; no termo, só
# a recusa de apagar e de mudar o texto, que é o que o SQLite alcança com WHEN.
SQLITE_REMOVER = [
    "DROP TRIGGER IF EXISTS trg_aceite_termo_imutavel_update;",
    "DROP TRIGGER IF EXISTS trg_aceite_termo_imutavel_delete;",
    "DROP TRIGGER IF EXISTS trg_termo_imutavel_update;",
    "DROP TRIGGER IF EXISTS trg_termo_imutavel_delete;",
]
SQLITE_CRIAR = SQLITE_REMOVER + [
    f"""
    CREATE TRIGGER trg_aceite_termo_imutavel_update
        BEFORE UPDATE ON aceite_termo
        BEGIN SELECT RAISE(ABORT, '{MENSAGEM_ACEITE}'); END;
    """,
    f"""
    CREATE TRIGGER trg_aceite_termo_imutavel_delete
        BEFORE DELETE ON aceite_termo
        BEGIN SELECT RAISE(ABORT, '{MENSAGEM_ACEITE}'); END;
    """,
    f"""
    CREATE TRIGGER trg_termo_imutavel_update
        BEFORE UPDATE ON termo
        WHEN NEW.titulo IS NOT OLD.titulo
          OR NEW.versao IS NOT OLD.versao
          OR NEW.texto IS NOT OLD.texto
          OR NEW.obrigatorio IS NOT OLD.obrigatorio
          OR NEW.validade_dias IS NOT OLD.validade_dias
          OR NEW.hash_conteudo IS NOT OLD.hash_conteudo
        BEGIN SELECT RAISE(ABORT, '{MENSAGEM_TERMO}'); END;
    """,
    f"""
    CREATE TRIGGER trg_termo_imutavel_delete
        BEFORE DELETE ON termo
        BEGIN SELECT RAISE(ABORT, '{MENSAGEM_TERMO}'); END;
    """,
]


def _executar(schema_editor, por_banco):
    for sql in por_banco.get(schema_editor.connection.vendor, []):
        # params=None: o % do plpgsql não é placeholder do driver.
        schema_editor.execute(sql, None)


def criar_triggers(apps, schema_editor):
    _executar(schema_editor, {"postgresql": POSTGRES_CRIAR, "sqlite": SQLITE_CRIAR})


def remover_triggers(apps, schema_editor):
    _executar(
        schema_editor, {"postgresql": POSTGRES_REMOVER, "sqlite": SQLITE_REMOVER}
    )


class Migration(migrations.Migration):

    dependencies = [
        ("core_api", "0019_termos_hash_prova"),
    ]

    operations = [
        migrations.RunPython(criar_triggers, remover_triggers),
    ]
