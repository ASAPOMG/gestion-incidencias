from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import record_event

from .models import (
    CanalOrigen,
    EstadoIncidencia,
    EvidenciaFotografica,
    FolioConsecutivo,
    HistorialIncidencia,
    Incidencia,
    TipoPersonaReportante,
    TipoEventoHistorial,
)
from .validators import process_photo


def _locked_counter_for_year(year):
    try:
        return FolioConsecutivo.objects.select_for_update().get(anio=year)
    except FolioConsecutivo.DoesNotExist:
        try:
            with transaction.atomic():
                FolioConsecutivo.objects.create(anio=year, ultimo_numero=0)
        except IntegrityError:
            pass
        return FolioConsecutivo.objects.select_for_update().get(anio=year)


def _next_folio(year):
    counter = _locked_counter_for_year(year)
    counter.ultimo_numero += 1
    if counter.ultimo_numero > 999_999:
        raise ValidationError("Se agotó el consecutivo anual de folios.")
    counter.save(update_fields=("ultimo_numero", "actualizado_en"))
    return f"INC-{year}-{counter.ultimo_numero:06d}"


def _reporter_data(*, actor, reporter_is_self, reporter_type, reporter_name, source_channel):
    if reporter_is_self:
        return {
            "registrado_por": actor,
            "reportante_usuario": actor,
            "tipo_reportante": TipoPersonaReportante.USUARIO_AUTENTICADO,
            "reportante_nombre": "",
            "canal_origen": CanalOrigen.SISTEMA,
        }

    valid_reporter_types = {
        value
        for value, _label in TipoPersonaReportante.choices
        if value != TipoPersonaReportante.USUARIO_AUTENTICADO
    }
    valid_external_channels = {
        value for value, _label in CanalOrigen.choices if value != CanalOrigen.SISTEMA
    }
    if reporter_type not in valid_reporter_types:
        raise ValidationError(
            {"tipo_reportante": "Seleccione el tipo de persona que comunicó la incidencia."}
        )
    if source_channel not in valid_external_channels:
        raise ValidationError({"canal_origen": "Seleccione el canal por el que llegó el reporte."})

    cleaned_name = (reporter_name or "").strip()
    if len(cleaned_name) > 120:
        raise ValidationError(
            {"reportante_nombre": "El nombre no puede exceder 120 caracteres."}
        )
    return {
        "registrado_por": actor,
        "reportante_usuario": None,
        "tipo_reportante": reporter_type,
        "reportante_nombre": cleaned_name,
        "canal_origen": source_channel,
    }


def _save_evidence(*, incident, actor, processed, followup=None):
    evidence = EvidenciaFotografica(
        incidencia=incident,
        seguimiento=followup,
        nombre_original=processed.original_name,
        tipo_mime=processed.mime_type,
        formato_origen=processed.source_format,
        tamano_bytes=processed.size,
        cargada_por=actor,
    )
    evidence.archivo.save(processed.content.name, processed.content, save=False)
    stored_name = evidence.archivo.name
    try:
        evidence.save()
    except Exception:
        evidence.archivo.storage.delete(stored_name)
        raise
    return evidence, stored_name


def create_incident(
    *,
    actor,
    title,
    description,
    category,
    location,
    priority,
    reporter_is_self=True,
    reporter_type=None,
    reporter_name="",
    source_channel=None,
    photo=None,
):
    if not category.activa:
        raise ValidationError({"categoria": "La categoría seleccionada no está activa."})
    if not location.activa:
        raise ValidationError({"ubicacion": "La ubicación seleccionada no está activa."})
    reporter_data = _reporter_data(
        actor=actor,
        reporter_is_self=reporter_is_self,
        reporter_type=reporter_type,
        reporter_name=reporter_name,
        source_channel=source_channel,
    )
    processed = process_photo(photo) if photo else None
    saved_file_names = []
    try:
        with transaction.atomic():
            year = timezone.localdate().year
            incident = Incidencia.objects.create(
                folio=_next_folio(year),
                titulo=title,
                descripcion=description,
                categoria=category,
                ubicacion=location,
                prioridad=priority,
                estado=EstadoIncidencia.REPORTADA,
                responsable=None,
                **reporter_data,
            )
            history = HistorialIncidencia.objects.create(
                incidencia=incident,
                tipo_evento=TipoEventoHistorial.CREADA,
                actor=actor,
                resumen=f"Incidencia creada con folio {incident.folio}",
                cambios={
                    "estado": EstadoIncidencia.REPORTADA,
                    "prioridad": priority,
                    "categoria_id": category.pk,
                    "categoria": category.nombre,
                    "ubicacion_id": location.pk,
                    "ubicacion": location.ruta,
                    "registrado_por_id": actor.pk,
                    "reportante_usuario_id": reporter_data["reportante_usuario"].pk
                    if reporter_data["reportante_usuario"]
                    else None,
                    "tipo_reportante": reporter_data["tipo_reportante"],
                    "canal_origen": reporter_data["canal_origen"],
                    "evidencia_inicial": bool(processed),
                },
            )
            record_event(
                action=AuditAction.INCIDENT_CREATED,
                actor=actor,
                target=incident,
                summary=f"Incidencia creada: {incident.folio}",
                metadata={
                    "folio": incident.folio,
                    "historial_id": history.pk,
                    "evidencia_inicial": bool(processed),
                    "tipo_reportante": reporter_data["tipo_reportante"],
                    "canal_origen": reporter_data["canal_origen"],
                },
            )
            if processed:
                evidence, stored_name = _save_evidence(
                    incident=incident,
                    actor=actor,
                    processed=processed,
                )
                saved_file_names.append(stored_name)
                _record_evidence_events(
                    incident=incident,
                    evidence=evidence,
                    actor=actor,
                    summary="Fotografía inicial agregada",
                )
        return incident
    except Exception:
        storage = EvidenciaFotografica._meta.get_field("archivo").storage
        for saved_file_name in saved_file_names:
            storage.delete(saved_file_name)
        raise


def _record_evidence_events(*, incident, evidence, actor, summary):
    followup_id = str(evidence.seguimiento_id) if evidence.seguimiento_id else None
    history = HistorialIncidencia.objects.create(
        incidencia=incident,
        tipo_evento=TipoEventoHistorial.EVIDENCIA_AGREGADA,
        actor=actor,
        resumen=summary,
        cambios={
            "evidencia_id": str(evidence.pk),
            "tipo_mime": evidence.tipo_mime,
            "formato_origen": evidence.formato_origen,
            "seguimiento_id": followup_id,
        },
    )
    record_event(
        action=AuditAction.INCIDENT_EVIDENCE_ADDED,
        actor=actor,
        target=evidence,
        summary=f"Evidencia agregada a {incident.folio}",
        metadata={
            "incidencia_id": incident.pk,
            "historial_id": history.pk,
            "tipo_mime": evidence.tipo_mime,
            "formato_origen": evidence.formato_origen,
            "seguimiento_id": followup_id,
        },
    )


def add_evidence(*, incident, actor, photo):
    processed = process_photo(photo)
    saved_file_name = None
    try:
        with transaction.atomic():
            locked_incident = Incidencia.objects.select_for_update().get(pk=incident.pk)
            evidence, saved_file_name = _save_evidence(
                incident=locked_incident,
                actor=actor,
                processed=processed,
            )
            _record_evidence_events(
                incident=locked_incident,
                evidence=evidence,
                actor=actor,
                summary="Fotografía agregada posteriormente",
            )
            Incidencia.objects.filter(pk=locked_incident.pk).update(actualizada_en=timezone.now())
        return evidence
    except Exception:
        if saved_file_name:
            EvidenciaFotografica._meta.get_field("archivo").storage.delete(saved_file_name)
        raise
