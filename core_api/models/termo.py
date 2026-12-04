"""
Termos e consentimento (AKA-109, LGPD art. 7º, I e art. 8º).

- Termo: texto que o usuário precisa aceitar (obrigatório) ou pode aceitar
  (opcional). Nova versão = novo registro; a anterior fica inativa.
  validade_dias (AKA-117): por quantos dias uma resposta vale. Depois disso o
  consentimento vence e o termo volta a ficar pendente.
- AceiteTermo: cada resposta do usuário (aceitou ou recusou/revogou), com a
  versão e a data. Nunca é editado: aceitar ou revogar grava uma linha nova,
  e vale a mais recente. Guarda só o id do usuário (banco de negócio).

Prova de consentimento (AKA-109, LGPD art. 8º, §2º: o ônus da prova é do
controlador):
- Cada versão de termo tem um hash SHA-256 do seu conteúdo (`hash_conteudo`),
  calculado ao cadastrar. O banco recusa alterar o conteúdo depois.
- Cada resposta guarda o hash do termo no momento (`hash_termo`), o hash do
  conjunto de termos em vigor (`hash_documento`) e o `lote_id` das respostas
  dadas juntas. O banco recusa alterar ou apagar uma resposta.

Versões do documento (AKA-120, pedido do professor: "um hash para cada
documento"):
- DocumentoTermos: cada versão do documento inteiro, isto é, do conjunto de
  termos em vigor, com o hash do conjunto e a data em que passou a valer.
  Uma versão nova de qualquer termo gera uma versão nova do documento.
- DocumentoTermosItem: quais versões de termo formavam aquele documento.
- AceiteTermo.documento: a versão do documento que o usuário viu ao responder.
  Assim a prova fica direta: no dia D, diante do documento de hash X (que tinha
  estes termos), o usuário aceitou A e B e recusou C.
Documento e itens são só de inclusão, também no banco.
"""

import hashlib
import json
import uuid

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

VALIDADE_PADRAO_DIAS = 365
VALIDADE_MAXIMA_DIAS = 3650


def calcular_hash_termo(titulo, versao, texto, obrigatorio, validade_dias) -> str:
    """SHA-256 do que o usuário consente: título, versão, texto e as regras
    (obrigatório e validade). JSON com chaves ordenadas, para o mesmo conteúdo
    dar sempre o mesmo hash."""
    conteudo = json.dumps(
        {
            "titulo": titulo,
            "versao": versao,
            "texto": texto,
            "obrigatorio": bool(obrigatorio),
            "validade_dias": validade_dias,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def calcular_hash_documento(hashes) -> str:
    """SHA-256 do conjunto de termos em vigor: junta os hashes de cada termo
    em ordem, então qualquer termo novo ou trocado muda o hash do conjunto."""
    return hashlib.sha256("\n".join(sorted(hashes)).encode("utf-8")).hexdigest()


class Termo(models.Model):
    titulo = models.CharField(max_length=150)
    texto = models.TextField()
    versao = models.CharField(max_length=20)
    obrigatorio = models.BooleanField(default=True)
    validade_dias = models.PositiveIntegerField(
        default=VALIDADE_PADRAO_DIAS,
        validators=[MinValueValidator(1), MaxValueValidator(VALIDADE_MAXIMA_DIAS)],
    )
    ativo = models.BooleanField(default=True)
    hash_conteudo = models.CharField(max_length=64, editable=False)
    criado_por_id = models.UUIDField(null=True, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core_api"
        db_table = "termo"
        ordering = ["-obrigatorio", "id"]
        verbose_name = "Termo"
        verbose_name_plural = "Termos"

    def calcular_hash(self) -> str:
        return calcular_hash_termo(
            self.titulo,
            self.versao,
            self.texto,
            self.obrigatorio,
            self.validade_dias,
        )

    @property
    def integro(self) -> bool:
        """O conteúdo de hoje ainda dá o hash gravado no cadastro."""
        return bool(self.hash_conteudo) and self.hash_conteudo == self.calcular_hash()

    def save(self, *args, **kwargs):
        # O hash é calculado no cadastro; depois o banco recusa mudar o conteúdo.
        if self.pk is None:
            self.hash_conteudo = self.calcular_hash()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.titulo} v{self.versao}"


class DocumentoTermos(models.Model):
    hash = models.CharField(max_length=64, unique=True, editable=False)
    vigente_desde = models.DateTimeField(auto_now_add=True)
    criado_por_id = models.UUIDField(null=True, blank=True)
    termos = models.ManyToManyField(
        Termo, through="DocumentoTermosItem", related_name="documentos"
    )

    class Meta:
        app_label = "core_api"
        db_table = "documento_termos"
        ordering = ["-vigente_desde", "-id"]
        verbose_name = "Versão do documento de termos"
        verbose_name_plural = "Versões do documento de termos"

    def calcular_hash(self) -> str:
        """Hash recalculado a partir dos termos que formam o documento."""
        return calcular_hash_documento(
            self.termos.values_list("hash_conteudo", flat=True)
        )

    def save(self, *args, **kwargs):
        # Só inclusão: o documento que o usuário viu não pode mudar depois.
        if self.pk is not None:
            raise ValueError("Versão do documento não pode ser alterada.")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Documento {self.pk} ({self.hash[:12]})"


class DocumentoTermosItem(models.Model):
    documento = models.ForeignKey(
        DocumentoTermos, on_delete=models.PROTECT, related_name="itens"
    )
    termo = models.ForeignKey(Termo, on_delete=models.PROTECT, related_name="+")

    class Meta:
        app_label = "core_api"
        db_table = "documento_termos_item"
        constraints = [
            models.UniqueConstraint(
                fields=["documento", "termo"], name="documento_termos_item_unico"
            )
        ]
        verbose_name = "Termo do documento"
        verbose_name_plural = "Termos do documento"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Termo do documento não pode ser alterado.")
        super().save(*args, **kwargs)


class AceiteTermo(models.Model):
    usuario_id = models.UUIDField()
    termo = models.ForeignKey(Termo, on_delete=models.PROTECT, related_name="aceites")
    versao = models.CharField(max_length=20)
    aceito = models.BooleanField()
    hash_termo = models.CharField(max_length=64, editable=False)
    hash_documento = models.CharField(max_length=64, editable=False)
    lote_id = models.UUIDField(default=uuid.uuid4, editable=False)
    # Nulo só nas respostas antigas que não deu para ligar a um documento.
    documento = models.ForeignKey(
        DocumentoTermos,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="aceites",
    )
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core_api"
        db_table = "aceite_termo"
        ordering = ["-criado_em", "-id"]
        indexes = [
            models.Index(
                fields=["usuario_id", "termo"], name="aceite_termo_usuario_idx"
            )
        ]
        verbose_name = "Aceite de termo"
        verbose_name_plural = "Aceites de termos"

    def save(self, *args, **kwargs):
        # Só inclusão: uma resposta nova é sempre uma linha nova.
        if self.pk is not None:
            raise ValueError(
                "Aceite de termo não pode ser alterado; grave uma nova resposta."
            )
        if not self.hash_termo:
            self.hash_termo = self.termo.hash_conteudo
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.usuario_id} - {self.termo_id} v{self.versao}: {self.aceito}"
