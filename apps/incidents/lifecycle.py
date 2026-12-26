from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Usuario
from apps.accounts.roles import ROLE_RESPONSABLE
from apps.audit.models import AuditAction
from apps.audit.services import record_event

from .models import EstadoIncidencia, HistorialIncidencia, Incidencia, TipoEventoHistorial


class LifecycleConflict(ValidationError):
    """La incidencia cambió después de que el usuario abrió la acción."""


def eligible_responsibles():
    return (
        Usuario.objects.filter(is_active=True, groups__name=ROLE_RESPONSABLE)
        .distinct()
        .order_by("first_name", "last_name", "username")
    )


def _eligible_responsible(responsible):
    if responsible is None:
        raise ValidationError({"responsable": "Seleccione un Responsable."})
    try:
        return eligible_responsibles().get(pk=responsible.pk)
    except Usuario.DoesNotExist as exc:
        raise ValidationError(
            {"responsable": "El usuario seleccionado no es un Responsable activo."}
        ) from exc


def _require_permission(actor, codename):
    if not getattr(actor, "is_authenticated", False) or not actor.has_perm(codename):
        raise PermissionDenied("No tiene permiso para realizar esta acción.")


def _normalize_optional_pk(value):
    if value in (None, "", "None"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _check_preconditions(incident, *, expected_state, expected_responsible_id=None):
    if incident.estado != expected_state:
        raise LifecycleConflict(
            "La incidencia cambió mientras realizaba la operación. Revise su estado actual."
        )
    if _normalize_optional_pk(expected_responsible_id) != incident.responsable_id:
        raise LifecycleConflict(
            "La asignación cambió mientras realizaba la operación. Revise el Responsable actual."
        )


def _clean_required_text(value, *, field, label, max_length):
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValidationError({field: f"{label} es obligatorio."})
    if len(cleaned) > max_length:
        raise ValidationError(
            {field: f"{label} no puede exceder {max_length:,} caracteres."}
        )
    return cleaned


def _user_snapshot(user):
    if user is None:
        return {"id": None, "usuario": ""}
    return {"id": user.pk, "usuario": user.username}


def _record_business_and_audit(
    *,
    incident,
    actor,
    history_type,
    history_summary,
    changes,
    audit_action,
    audit_summary,
):
    history = HistorialIncidencia.objects.create(
        incidencia=incident,
        tipo_evento=history_type,
        actor=actor,
        resumen=history_summary,
        cambios=changes,
    )
    audit_metadata = {
        "folio": incident.folio,
        "historial_id": history.pk,
        "estado_anterior": changes.get("estado_anterior"),
        "estado_nuevo": changes.get("estado_nuevo"),
    }
    for key in ("responsable_anterior_id", "responsable_nuevo_id", "responsable_id"):
        if key in changes:
            audit_metadata[key] = changes[key]
    record_event(
        action=audit_action,
        actor=actor,
        target=incident,
        summary=audit_summary,
        metadata=audit_metadata,
    )
    return history


def _locked_incident(pk):
    return Incidencia.objects.select_for_update(of=("self",)).get(pk=pk)


@transaction.atomic
def assign_incident(
    *, incident, actor, responsible, expected_state, expected_responsible_id=None
):
    _require_permission(actor, "incidents.assign_incidencia")
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    if locked.estado != EstadoIncidencia.REPORTADA or locked.responsable_id is not None:
        raise ValidationError("Solo una incidencia reportada y sin Responsable puede asignarse.")

    selected = _eligible_responsible(responsible)
    now = timezone.now()
    locked.responsable = selected
    locked.estado = EstadoIncidencia.ASIGNADA
    locked.asignada_en = now
    locked.actualizada_en = now
    locked.save(
        update_fields=("responsable", "estado", "asignada_en", "actualizada_en")
    )
    snapshot = _user_snapshot(selected)
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.ASIGNADA,
        history_summary=f"Responsable asignado: {selected}",
        changes={
            "estado_anterior": EstadoIncidencia.REPORTADA,
            "estado_nuevo": EstadoIncidencia.ASIGNADA,
            "responsable_nuevo_id": snapshot["id"],
            "responsable_nuevo_usuario": snapshot["usuario"],
        },
        audit_action=AuditAction.INCIDENT_ASSIGNED,
        audit_summary=f"Incidencia asignada: {locked.folio}",
    )
    return locked


@transaction.atomic
def reassign_incident(
    *,
    incident,
    actor,
    responsible,
    reason,
    expected_state,
    expected_responsible_id,
):
    _require_permission(actor, "incidents.reassign_incidencia")
    cleaned_reason = _clean_required_text(
        reason,
        field="motivo",
        label="El motivo de reasignación",
        max_length=500,
    )
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    if locked.estado not in (EstadoIncidencia.ASIGNADA, EstadoIncidencia.EN_ATENCION):
        raise ValidationError("La incidencia no puede reasignarse desde su estado actual.")

    selected = _eligible_responsible(responsible)
    previous = locked.responsable
    if previous is None:
        raise ValidationError("La incidencia no tiene un Responsable que pueda reasignarse.")
    if previous.pk == selected.pk:
        raise ValidationError({"responsable": "Seleccione un Responsable diferente al actual."})

    previous_state = locked.estado
    new_state = (
        EstadoIncidencia.ASIGNADA
        if previous_state == EstadoIncidencia.EN_ATENCION
        else previous_state
    )
    now = timezone.now()
    locked.responsable = selected
    locked.estado = new_state
    locked.actualizada_en = now
    locked.save(update_fields=("responsable", "estado", "actualizada_en"))
    previous_snapshot = _user_snapshot(previous)
    selected_snapshot = _user_snapshot(selected)
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.REASIGNADA,
        history_summary=f"Responsable reasignado de {previous} a {selected}",
        changes={
            "estado_anterior": previous_state,
            "estado_nuevo": new_state,
            "responsable_anterior_id": previous_snapshot["id"],
            "responsable_anterior_usuario": previous_snapshot["usuario"],
            "responsable_nuevo_id": selected_snapshot["id"],
            "responsable_nuevo_usuario": selected_snapshot["usuario"],
            "motivo": cleaned_reason,
        },
        audit_action=AuditAction.INCIDENT_REASSIGNED,
        audit_summary=f"Incidencia reasignada: {locked.folio}",
    )
    return locked


@transaction.atomic
def start_attention(
    *, incident, actor, expected_state, expected_responsible_id
):
    _require_permission(actor, "incidents.start_attention_incidencia")
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    if locked.estado != EstadoIncidencia.ASIGNADA:
        raise ValidationError("Solo puede iniciarse la atención de una incidencia asignada.")
    if locked.responsable_id != actor.pk:
        raise PermissionDenied("Solo el Responsable actual puede iniciar la atención.")

    now = timezone.now()
    locked.estado = EstadoIncidencia.EN_ATENCION
    if locked.atencion_iniciada_en is None:
        locked.atencion_iniciada_en = now
    locked.actualizada_en = now
    locked.save(update_fields=("estado", "atencion_iniciada_en", "actualizada_en"))
    snapshot = _user_snapshot(locked.responsable)
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.ATENCION_INICIADA,
        history_summary=f"Atención iniciada por {locked.responsable}",
        changes={
            "estado_anterior": EstadoIncidencia.ASIGNADA,
            "estado_nuevo": EstadoIncidencia.EN_ATENCION,
            "responsable_id": snapshot["id"],
            "responsable_usuario": snapshot["usuario"],
        },
        audit_action=AuditAction.INCIDENT_ATTENTION_STARTED,
        audit_summary=f"Atención iniciada: {locked.folio}",
    )
    return locked


@transaction.atomic
def resolve_incident(
    *, incident, actor, resolution_summary, expected_state, expected_responsible_id
):
    _require_permission(actor, "incidents.resolve_incidencia")
    cleaned_summary = _clean_required_text(
        resolution_summary,
        field="resumen_resolucion",
        label="El resumen de resolución",
        max_length=2000,
    )
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    if locked.estado != EstadoIncidencia.EN_ATENCION:
        raise ValidationError("Solo puede resolverse una incidencia en atención.")
    if locked.responsable_id != actor.pk:
        raise PermissionDenied("Solo el Responsable actual puede declarar la resolución.")

    now = timezone.now()
    locked.estado = EstadoIncidencia.RESUELTA
    locked.resuelta_en = now
    locked.actualizada_en = now
    locked.save(update_fields=("estado", "resuelta_en", "actualizada_en"))
    snapshot = _user_snapshot(locked.responsable)
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.RESUELTA,
        history_summary=f"Incidencia declarada resuelta por {locked.responsable}",
        changes={
            "estado_anterior": EstadoIncidencia.EN_ATENCION,
            "estado_nuevo": EstadoIncidencia.RESUELTA,
            "responsable_id": snapshot["id"],
            "responsable_usuario": snapshot["usuario"],
            "resumen_resolucion": cleaned_summary,
        },
        audit_action=AuditAction.INCIDENT_RESOLVED,
        audit_summary=f"Incidencia resuelta: {locked.folio}",
    )
    return locked


@transaction.atomic
def close_incident(*, incident, actor, expected_state, expected_responsible_id):
    _require_permission(actor, "incidents.close_incidencia")
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    if locked.estado != EstadoIncidencia.RESUELTA:
        raise ValidationError("Solo puede cerrarse una incidencia resuelta.")

    now = timezone.now()
    locked.estado = EstadoIncidencia.CERRADA
    locked.cerrada_en = now
    locked.actualizada_en = now
    locked.save(update_fields=("estado", "cerrada_en", "actualizada_en"))
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.CERRADA,
        history_summary=f"Cierre administrativo validado por {actor}",
        changes={
            "estado_anterior": EstadoIncidencia.RESUELTA,
            "estado_nuevo": EstadoIncidencia.CERRADA,
            "responsable_id": locked.responsable_id,
        },
        audit_action=AuditAction.INCIDENT_CLOSED,
        audit_summary=f"Incidencia cerrada: {locked.folio}",
    )
    return locked


@transaction.atomic
def return_to_attention(
    *, incident, actor, reason, expected_state, expected_responsible_id
):
    _require_permission(actor, "incidents.return_to_attention_incidencia")
    cleaned_reason = _clean_required_text(
        reason,
        field="motivo",
        label="El motivo de devolución",
        max_length=500,
    )
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    if locked.estado != EstadoIncidencia.RESUELTA:
        raise ValidationError("Solo puede devolverse una incidencia resuelta.")

    previous_resolution_at = locked.resuelta_en
    now = timezone.now()
    locked.estado = EstadoIncidencia.EN_ATENCION
    locked.resuelta_en = None
    locked.actualizada_en = now
    locked.save(update_fields=("estado", "resuelta_en", "actualizada_en"))
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.DEVUELTA_A_ATENCION,
        history_summary=f"Incidencia devuelta a atención por {actor}",
        changes={
            "estado_anterior": EstadoIncidencia.RESUELTA,
            "estado_nuevo": EstadoIncidencia.EN_ATENCION,
            "responsable_id": locked.responsable_id,
            "motivo": cleaned_reason,
            "resolucion_anterior_en": previous_resolution_at.isoformat()
            if previous_resolution_at
            else None,
        },
        audit_action=AuditAction.INCIDENT_RETURNED_TO_ATTENTION,
        audit_summary=f"Incidencia devuelta a atención: {locked.folio}",
    )
    return locked


@transaction.atomic
def cancel_incident(
    *, incident, actor, reason, expected_state, expected_responsible_id
):
    _require_permission(actor, "incidents.cancel_incidencia")
    cleaned_reason = _clean_required_text(
        reason,
        field="motivo",
        label="El motivo de cancelación",
        max_length=500,
    )
    locked = _locked_incident(incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
    )
    allowed_states = (
        EstadoIncidencia.REPORTADA,
        EstadoIncidencia.ASIGNADA,
        EstadoIncidencia.EN_ATENCION,
    )
    if locked.estado not in allowed_states:
        raise ValidationError(
            "Solo puede cancelarse una incidencia reportada, asignada o en atención."
        )

    previous_state = locked.estado
    now = timezone.now()
    locked.estado = EstadoIncidencia.CANCELADA
    locked.cancelada_en = now
    locked.actualizada_en = now
    locked.save(update_fields=("estado", "cancelada_en", "actualizada_en"))
    _record_business_and_audit(
        incident=locked,
        actor=actor,
        history_type=TipoEventoHistorial.CANCELADA,
        history_summary=f"Incidencia cancelada por {actor}",
        changes={
            "estado_anterior": previous_state,
            "estado_nuevo": EstadoIncidencia.CANCELADA,
            "responsable_id": locked.responsable_id,
            "motivo": cleaned_reason,
        },
        audit_action=AuditAction.INCIDENT_CANCELLED,
        audit_summary=f"Incidencia cancelada: {locked.folio}",
    )
    return locked


def available_actions(actor, incident):
    is_current_responsible = incident.responsable_id == getattr(actor, "pk", None)
    return {
        "assign": actor.has_perm("incidents.assign_incidencia")
        and incident.estado == EstadoIncidencia.REPORTADA
        and incident.responsable_id is None,
        "reassign": actor.has_perm("incidents.reassign_incidencia")
        and incident.estado in (EstadoIncidencia.ASIGNADA, EstadoIncidencia.EN_ATENCION)
        and incident.responsable_id is not None,
        "start_attention": actor.has_perm("incidents.start_attention_incidencia")
        and is_current_responsible
        and incident.estado == EstadoIncidencia.ASIGNADA,
        "resolve": actor.has_perm("incidents.resolve_incidencia")
        and is_current_responsible
        and incident.estado == EstadoIncidencia.EN_ATENCION,
        "close": actor.has_perm("incidents.close_incidencia")
        and incident.estado == EstadoIncidencia.RESUELTA,
        "cancel": actor.has_perm("incidents.cancel_incidencia")
        and incident.estado
        in (
            EstadoIncidencia.REPORTADA,
            EstadoIncidencia.ASIGNADA,
            EstadoIncidencia.EN_ATENCION,
        ),
        "return_to_attention": actor.has_perm("incidents.return_to_attention_incidencia")
        and incident.estado == EstadoIncidencia.RESUELTA,
    }
