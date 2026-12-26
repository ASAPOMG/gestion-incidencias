from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import record_event

from .models import (
    EstadoIncidencia,
    HistorialIncidencia,
    Incidencia,
    SeguimientoIncidencia,
    TipoEventoHistorial,
)
from .services import _record_evidence_events, _save_evidence
from .validators import process_photo


MAX_FOLLOWUP_PHOTOS = 3


class FollowupConflict(ValidationError):
    """La incidencia cambió después de que el Responsable abrió el formulario."""


def user_can_add_followup(user, incident):
    return bool(
        getattr(user, "is_authenticated", False)
        and user.has_perm("incidents.add_seguimientoincidencia")
        and incident.estado == EstadoIncidencia.EN_ATENCION
        and incident.responsable_id == user.pk
    )


def _clean_description(value):
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValidationError({"descripcion": "La descripción de actividades es obligatoria."})
    if len(cleaned) > 2000:
        raise ValidationError(
            {"descripcion": "La descripción no puede exceder 2,000 caracteres."}
        )
    return cleaned


def _normalize_optional_pk(value):
    if value in (None, "", "None"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _validate_preconditions(incident, *, expected_state, expected_responsible_id):
    if incident.estado != expected_state:
        raise FollowupConflict(
            "La incidencia cambió mientras registraba el seguimiento. Revise su estado actual."
        )
    if incident.responsable_id != _normalize_optional_pk(expected_responsible_id):
        raise FollowupConflict(
            "La asignación cambió mientras registraba el seguimiento. Revise el Responsable actual."
        )


def _cleanup_files(stored_names):
    from .models import EvidenciaFotografica

    storage = EvidenciaFotografica._meta.get_field("archivo").storage
    for stored_name in stored_names:
        storage.delete(stored_name)


def create_followup(
    *,
    incident,
    actor,
    description,
    photos,
    expected_state,
    expected_responsible_id,
):
    if not getattr(actor, "is_authenticated", False) or not actor.has_perm(
        "incidents.add_seguimientoincidencia"
    ):
        raise PermissionDenied("No tiene permiso para registrar seguimientos.")

    cleaned_description = _clean_description(description)
    selected_photos = list(photos or ())
    if len(selected_photos) > MAX_FOLLOWUP_PHOTOS:
        raise ValidationError(
            {"fotografias": "Puede adjuntar como máximo 3 fotografías por seguimiento."}
        )
    processed_photos = [process_photo(photo) for photo in selected_photos]
    stored_names = []

    try:
        with transaction.atomic():
            locked = Incidencia.objects.select_for_update(of=("self",)).get(pk=incident.pk)
            _validate_preconditions(
                locked,
                expected_state=expected_state,
                expected_responsible_id=expected_responsible_id,
            )
            if locked.estado != EstadoIncidencia.EN_ATENCION:
                raise ValidationError(
                    "Los seguimientos solo pueden registrarse mientras la incidencia está en atención."
                )
            if locked.responsable_id != actor.pk:
                raise PermissionDenied(
                    "Solo el Responsable actual puede registrar seguimientos."
                )

            followup = SeguimientoIncidencia.objects.create(
                incidencia=locked,
                autor=actor,
                responsable_al_registrar=locked.responsable,
                descripcion=cleaned_description,
            )
            history = HistorialIncidencia.objects.create(
                incidencia=locked,
                tipo_evento=TipoEventoHistorial.SEGUIMIENTO_AGREGADO,
                actor=actor,
                resumen="Seguimiento operativo agregado",
                cambios={
                    "seguimiento_id": str(followup.pk),
                    "responsable_id": locked.responsable_id,
                    "cantidad_evidencias": len(processed_photos),
                },
            )

            for processed in processed_photos:
                evidence, stored_name = _save_evidence(
                    incident=locked,
                    actor=actor,
                    processed=processed,
                    followup=followup,
                )
                stored_names.append(stored_name)
                _record_evidence_events(
                    incident=locked,
                    evidence=evidence,
                    actor=actor,
                    summary="Fotografía asociada a seguimiento operativo",
                )

            record_event(
                action=AuditAction.INCIDENT_FOLLOWUP_ADDED,
                actor=actor,
                target=followup,
                summary=f"Seguimiento agregado a {locked.folio}",
                metadata={
                    "incidencia_id": locked.pk,
                    "folio": locked.folio,
                    "seguimiento_id": str(followup.pk),
                    "responsable_id": locked.responsable_id,
                    "historial_id": history.pk,
                    "cantidad_evidencias": len(processed_photos),
                },
            )
            Incidencia.objects.filter(pk=locked.pk).update(actualizada_en=timezone.now())
        return followup
    except Exception:
        _cleanup_files(stored_names)
        raise
