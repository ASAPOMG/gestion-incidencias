from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import record_event
from apps.catalogs.models import Categoria, Ubicacion

from .models import (
    ACTIVE_INCIDENT_STATES,
    HistorialIncidencia,
    Incidencia,
    Prioridad,
    TipoEventoHistorial,
)


class ClassificationConflict(ValidationError):
    """La incidencia cambió después de abrir la revisión."""


def user_can_reclassify(actor, incident):
    return (
        getattr(actor, "is_authenticated", False)
        and actor.has_perm("incidents.reclassify_incidencia")
        and incident.estado in ACTIVE_INCIDENT_STATES
    )


def _normalize_pk(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _clean_reason(value):
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValidationError({"motivo": "El motivo de la revisión es obligatorio."})
    if len(cleaned) > 500:
        raise ValidationError(
            {"motivo": "El motivo de la revisión no puede exceder 500 caracteres."}
        )
    return cleaned


def _check_preconditions(
    incident,
    *,
    expected_state,
    expected_responsible_id,
    expected_category_id,
    expected_location_id,
    expected_priority,
):
    stale = (
        incident.estado != expected_state
        or incident.responsable_id != (
            None
            if expected_responsible_id in (None, "", "None")
            else _normalize_pk(expected_responsible_id)
        )
        or incident.categoria_id != _normalize_pk(expected_category_id)
        or incident.ubicacion_id != _normalize_pk(expected_location_id)
        or incident.prioridad != expected_priority
    )
    if stale:
        raise ClassificationConflict(
            "La incidencia cambió mientras realizaba la revisión. "
            "Consulte sus datos actuales e intente nuevamente."
        )


def _get_category(value, *, current_id):
    try:
        category = Categoria.objects.get(pk=getattr(value, "pk", value))
    except (Categoria.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError({"categoria": "Seleccione una categoría válida."}) from exc
    if not category.activa and category.pk != current_id:
        raise ValidationError(
            {"categoria": "No puede reclasificar a una categoría inactiva."}
        )
    return category


def _get_location(value, *, current_id):
    try:
        location = Ubicacion.objects.select_related("padre").get(
            pk=getattr(value, "pk", value)
        )
    except (Ubicacion.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError({"ubicacion": "Seleccione una ubicación válida."}) from exc
    if not location.activa and location.pk != current_id:
        raise ValidationError(
            {"ubicacion": "No puede reclasificar a una ubicación inactiva."}
        )
    return location


def _priority_snapshot(value):
    labels = dict(Prioridad.choices)
    return {"codigo": value, "etiqueta": labels[value]}


def _category_snapshot(value):
    return {"id": value.pk, "nombre": value.nombre}


def _location_snapshot(value):
    return {"id": value.pk, "ruta": value.ruta}


@transaction.atomic
def review_classification(
    *,
    incident,
    actor,
    category,
    location,
    priority,
    reason,
    expected_state,
    expected_responsible_id,
    expected_category_id,
    expected_location_id,
    expected_priority,
):
    if not getattr(actor, "is_authenticated", False) or not actor.has_perm(
        "incidents.reclassify_incidencia"
    ):
        raise PermissionDenied("No tiene permiso para revisar la clasificación.")

    cleaned_reason = _clean_reason(reason)
    locked = Incidencia.objects.select_for_update(of=("self",)).get(pk=incident.pk)
    _check_preconditions(
        locked,
        expected_state=expected_state,
        expected_responsible_id=expected_responsible_id,
        expected_category_id=expected_category_id,
        expected_location_id=expected_location_id,
        expected_priority=expected_priority,
    )
    if locked.estado not in ACTIVE_INCIDENT_STATES:
        raise ValidationError(
            "La clasificación solo puede revisarse mientras la incidencia esté activa."
        )

    selected_category = _get_category(category, current_id=locked.categoria_id)
    selected_location = _get_location(location, current_id=locked.ubicacion_id)
    if priority not in Prioridad.values:
        raise ValidationError({"prioridad": "Seleccione una prioridad válida."})

    previous_category = locked.categoria
    previous_location = locked.ubicacion
    previous_priority = locked.prioridad
    changed_fields = []
    if previous_category.pk != selected_category.pk:
        changed_fields.append("categoria")
    if previous_location.pk != selected_location.pk:
        changed_fields.append("ubicacion")
    if previous_priority != priority:
        changed_fields.append("prioridad")
    outcome = "MODIFICADA" if changed_fields else "CONFIRMADA"

    locked.categoria = selected_category
    locked.ubicacion = selected_location
    locked.prioridad = priority
    locked.actualizada_en = timezone.now()
    locked.save(
        update_fields=("categoria", "ubicacion", "prioridad", "actualizada_en")
    )

    changes = {
        "resultado": outcome,
        "motivo": cleaned_reason,
        "campos_modificados": changed_fields,
        "categoria_anterior": _category_snapshot(previous_category),
        "categoria_nueva": _category_snapshot(selected_category),
        "ubicacion_anterior": _location_snapshot(previous_location),
        "ubicacion_nueva": _location_snapshot(selected_location),
        "prioridad_anterior": _priority_snapshot(previous_priority),
        "prioridad_nueva": _priority_snapshot(priority),
    }
    if changed_fields:
        fields_label = ", ".join(changed_fields)
        summary = f"Clasificación administrativa modificada: {fields_label}."
    else:
        summary = "Clasificación administrativa confirmada sin cambios."
    history = HistorialIncidencia.objects.create(
        incidencia=locked,
        tipo_evento=TipoEventoHistorial.CLASIFICACION_REVISADA,
        actor=actor,
        resumen=summary,
        cambios=changes,
    )
    record_event(
        action=AuditAction.INCIDENT_CLASSIFICATION_REVIEWED,
        actor=actor,
        target=locked,
        summary=f"Clasificación revisada: {locked.folio}",
        metadata={
            "folio": locked.folio,
            "historial_id": history.pk,
            "resultado": outcome,
            "campos_modificados": changed_fields,
            "categoria_anterior_id": previous_category.pk,
            "categoria_nueva_id": selected_category.pk,
            "ubicacion_anterior_id": previous_location.pk,
            "ubicacion_nueva_id": selected_location.pk,
            "prioridad_anterior": previous_priority,
            "prioridad_nueva": priority,
        },
    )
    return locked, history
