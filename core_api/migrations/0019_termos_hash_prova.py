"""
Hash dos termos e prova de consentimento (AKA-109, LGPD art. 8º, §2º).

- Termo.hash_conteudo: SHA-256 do conteúdo de cada versão do termo.
- AceiteTermo.hash_termo: o hash do termo no momento da resposta.
- AceiteTermo.hash_documento: o hash do conjunto de termos em vigor no momento
  da resposta (vazio nas respostas anteriores a esta migration, que não
  guardaram o conjunto).
- AceiteTermo.lote_id: liga as respostas dadas juntas, na mesma tela.

Os termos e as respostas que já existem recebem o hash agora. O cálculo fica
copiado aqui, congelado: uma mudança futura no cálculo não pode reescrever o
passado desta migration.

Os triggers que travam o conteúdo vêm na migration seguinte (0020).
"""

import hashlib
import json
import uuid

from django.db import migrations, models


def _hash_termo(termo) -> str:
    conteudo = json.dumps(
        {
            "titulo": termo.titulo,
            "versao": termo.versao,
            "texto": termo.texto,
            "obrigatorio": bool(termo.obrigatorio),
            "validade_dias": termo.validade_dias,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def preencher_hashes(apps, schema_editor):
    Termo = apps.get_model("core_api", "Termo")
    AceiteTermo = apps.get_model("core_api", "AceiteTermo")
    hashes = {}
    for termo in Termo.objects.all():
        hashes[termo.id] = _hash_termo(termo)
        Termo.objects.filter(pk=termo.pk).update(hash_conteudo=hashes[termo.id])
    for aceite in AceiteTermo.objects.all():
        # Cada resposta antiga vira o seu próprio lote: não há como saber quais
        # foram dadas juntas.
        AceiteTermo.objects.filter(pk=aceite.pk).update(
            hash_termo=hashes[aceite.termo_id], lote_id=uuid.uuid4()
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core_api", "0018_incidente_seguranca"),
    ]

    operations = [
        migrations.AddField(
            model_name="termo",
            name="hash_conteudo",
            field=models.CharField(default="", editable=False, max_length=64),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="aceitetermo",
            name="hash_termo",
            field=models.CharField(default="", editable=False, max_length=64),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="aceitetermo",
            name="hash_documento",
            field=models.CharField(default="", editable=False, max_length=64),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="aceitetermo",
            name="lote_id",
            field=models.UUIDField(default=uuid.uuid4, editable=False),
        ),
        migrations.RunPython(preencher_hashes, migrations.RunPython.noop),
    ]
