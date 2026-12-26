from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class AuditAction(models.TextChoices):
    LOGIN_SUCCESS = "login_success", "Inicio de sesión exitoso"
    LOGOUT = "logout", "Cierre de sesión"
    USER_CREATED = "user_created", "Cuenta creada"
    USER_UPDATED = "user_updated", "Cuenta actualizada"
    USER_ACTIVATED = "user_activated", "Cuenta activada"
    USER_DEACTIVATED = "user_deactivated", "Cuenta desactivada"
    USER_ROLES_CHANGED = "user_roles_changed", "Roles modificados"
    CATEGORY_CREATED = "category_created", "Categoría creada"
    CATEGORY_UPDATED = "category_updated", "Categoría actualizada"
    LOCATION_CREATED = "location_created", "Ubicación creada"
    LOCATION_UPDATED = "location_updated", "Ubicación actualizada"
    INCIDENT_CREATED = "incident_created", "Incidencia creada"
    INCIDENT_EVIDENCE_ADDED = "incident_evidence_added", "Evidencia de incidencia agregada"
    INCIDENT_ASSIGNED = "incident_assigned", "Incidencia asignada"
    INCIDENT_REASSIGNED = "incident_reassigned", "Incidencia reasignada"
    INCIDENT_ATTENTION_STARTED = "incident_attention_started", "Atención de incidencia iniciada"
    INCIDENT_RESOLVED = "incident_resolved", "Incidencia resuelta"
    INCIDENT_CLOSED = "incident_closed", "Incidencia cerrada"
    INCIDENT_CANCELLED = "incident_cancelled", "Incidencia cancelada"
    INCIDENT_RETURNED_TO_ATTENTION = (
        "incident_returned_to_attention",
        "Incidencia devuelta a atención",
    )
    INCIDENT_FOLLOWUP_ADDED = "incident_followup_added", "Seguimiento operativo agregado"
    INCIDENT_CLASSIFICATION_REVIEWED = (
        "incident_classification_reviewed",
        "Clasificación administrativa revisada",
    )


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Los eventos de auditoría no pueden modificarse.")

    def delete(self):
        raise ValidationError("Los eventos de auditoría no pueden eliminarse.")


class AuditEvent(models.Model):
    action = models.CharField("acción", max_length=40, choices=AuditAction.choices, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="actor",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_events",
    )
    target_type = models.CharField("tipo de objeto", max_length=100, blank=True)
    target_id = models.CharField("identificador del objeto", max_length=64, blank=True)
    summary = models.CharField("resumen", max_length=255)
    metadata = models.JSONField("metadatos", default=dict, blank=True)
    created_at = models.DateTimeField("fecha", auto_now_add=True, db_index=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        verbose_name = "evento de auditoría"
        verbose_name_plural = "eventos de auditoría"
        ordering = ("-created_at", "-pk")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Los eventos de auditoría no pueden modificarse.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Los eventos de auditoría no pueden eliminarse.")

    def __str__(self):
        return f"{self.get_action_display()} — {self.created_at:%Y-%m-%d %H:%M:%S}"
