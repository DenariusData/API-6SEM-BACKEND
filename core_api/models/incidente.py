"""
Incidente de segurança confirmado pelo administrador (AKA-113).

A LGPD (art. 48) e a Resolução CD/ANPD nº 15/2024 pedem que, quando um
incidente afeta dados pessoais e pode causar risco ou dano relevante, o
controlador comunique a ANPD e os titulares afetados em até 3 dias úteis.
O AKA-78 só detecta e avisa o administrador; um alerta pode ser falso
positivo. Quando o administrador confirma que houve incidente, este registro
guarda o que foi comunicado e a quem, e o sistema manda um e-mail individual
a cada titular afetado.

Guarda só ids de usuário (banco de negócio). É só de inclusão: o registro é a
prova de que a comunicação foi feita, então não pode ser alterado.
"""

from django.db import models


class AbrangenciaIncidente(models.TextChoices):
    TODOS = "TODOS", "Todos os usuários"
    SELECIONADOS = "SELECIONADOS", "Usuários selecionados"


class IncidenteSeguranca(models.Model):
    # Linha ALERTA_SEGURANCA do log de auditoria que originou o incidente.
    # Nula quando o administrador registra um incidente sem alerta.
    alerta_log_id = models.BigIntegerField(null=True, blank=True, unique=True)
    descricao = models.TextField()
    dados_afetados = models.TextField()
    medidas = models.TextField()
    recomendacoes = models.TextField()
    contato = models.CharField(max_length=200)
    abrangencia = models.CharField(max_length=20, choices=AbrangenciaIncidente.choices)
    # Ids (texto) de quem foi avisado, resolvidos no envio, também quando
    # "todos". Nada de nome ou e-mail aqui.
    usuarios_notificados = models.JSONField(default=list, blank=True)
    titulares_notificados = models.PositiveIntegerField(default=0)
    confirmado_por_id = models.UUIDField()
    confirmado_em = models.DateTimeField(auto_now_add=True)
    prazo_anpd = models.DateField()

    class Meta:
        app_label = "core_api"
        db_table = "incidente_seguranca"
        ordering = ["-confirmado_em", "-id"]
        verbose_name = "Incidente de segurança"
        verbose_name_plural = "Incidentes de segurança"

    def save(self, *args, **kwargs):
        # Só inclusão: a comunicação feita não pode ser reescrita depois.
        if self.pk is not None:
            raise ValueError("Incidente confirmado não pode ser alterado.")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Incidente {self.pk} ({self.confirmado_em:%d/%m/%Y})"
