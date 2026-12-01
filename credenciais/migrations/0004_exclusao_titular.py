"""
Backup da exclusão direto no banco (AKA-119, LGPD art. 18, VI).

Quem pediu a exclusão da conta não pode voltar com um backup restaurado. Em
vez de um arquivo fora do banco, o próprio PostgreSQL guarda e impõe a regra:

1. Tabela `exclusao_titular`: só o uuid e a data. Só inclusão (trigger
   `trg_exclusao_titular_imutavel` recusa UPDATE e DELETE), no mesmo modelo
   do log de auditoria (AKA-80).

2. Trigger `trg_usuario_excluido` (BEFORE INSERT em `usuario`): se o id está em
   `exclusao_titular`, a linha simplesmente não entra. Vale para o ORM, o
   shell, SQL direto e `pg_restore --data-only` (os triggers existentes
   disparam no COPY).

3. Função `aplicar_exclusoes_credenciais()`: apaga de `usuario` quem está em
   `exclusao_titular` e devolve quantos foram. Serve para a restauração
   completa (`pg_restore --clean`), em que o pg_dump recria os triggers só
   depois de carregar os dados e, por isso, o passo 2 não pega.

As funções fixam `search_path = public` e qualificam as tabelas: o `pg_restore`
esvazia o search_path durante a carga, e sem isso o trigger não acharia
`exclusao_titular` no meio do COPY.

TRUNCATE não é bloqueado de propósito, como no log (0010): o
TransactionTestCase do Django limpa as tabelas com TRUNCATE.
"""

from django.db import migrations, models
import django.utils.timezone

CRIAR = [
    """
    CREATE OR REPLACE FUNCTION fn_exclusao_titular_imutavel() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION
            'exclusao_titular é só de inclusão: não pode ser alterada nem apagada (AKA-119).'
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$ LANGUAGE plpgsql;
    """,
    """
    DROP TRIGGER IF EXISTS trg_exclusao_titular_imutavel ON exclusao_titular;
    CREATE TRIGGER trg_exclusao_titular_imutavel
        BEFORE UPDATE OR DELETE ON exclusao_titular
        FOR EACH ROW EXECUTE FUNCTION fn_exclusao_titular_imutavel();
    """,
    """
    CREATE OR REPLACE FUNCTION fn_usuario_excluido() RETURNS trigger AS $$
    BEGIN
        IF EXISTS (SELECT 1 FROM public.exclusao_titular WHERE usuario_id = NEW.id) THEN
            RETURN NULL;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql SET search_path = public;
    """,
    """
    DROP TRIGGER IF EXISTS trg_usuario_excluido ON usuario;
    CREATE TRIGGER trg_usuario_excluido
        BEFORE INSERT ON usuario
        FOR EACH ROW EXECUTE FUNCTION fn_usuario_excluido();
    """,
    """
    CREATE OR REPLACE FUNCTION aplicar_exclusoes_credenciais() RETURNS integer AS $$
    DECLARE
        apagados integer;
    BEGIN
        DELETE FROM public.usuario
        WHERE id IN (SELECT usuario_id FROM public.exclusao_titular);
        GET DIAGNOSTICS apagados = ROW_COUNT;
        RETURN apagados;
    END;
    $$ LANGUAGE plpgsql SET search_path = public;
    """,
]

REMOVER = [
    "DROP FUNCTION IF EXISTS aplicar_exclusoes_credenciais();",
    "DROP TRIGGER IF EXISTS trg_usuario_excluido ON usuario;",
    "DROP FUNCTION IF EXISTS fn_usuario_excluido();",
    "DROP TRIGGER IF EXISTS trg_exclusao_titular_imutavel ON exclusao_titular;",
    "DROP FUNCTION IF EXISTS fn_exclusao_titular_imutavel();",
]


class Migration(migrations.Migration):
    dependencies = [("credenciais", "0003_usuario_confirmacao_enviada_em_and_more")]

    operations = [
        migrations.CreateModel(
            name="ExclusaoTitular",
            fields=[
                ("usuario_id", models.UUIDField(primary_key=True, serialize=False)),
                (
                    "excluido_em",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
            ],
            options={
                "verbose_name": "Exclusão de titular",
                "verbose_name_plural": "Exclusões de titulares",
                "db_table": "exclusao_titular",
            },
        ),
        migrations.RunSQL(CRIAR, reverse_sql=REMOVER),
    ]
