import os
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from PIL import Image

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)
from apps.audit.models import AuditAction, AuditEvent
from apps.catalogs.models import Categoria, Ubicacion

from ..followups import create_followup
from ..lifecycle import assign_incident, reassign_incident, start_attention
from ..models import (
    EstadoIncidencia,
    EvidenciaFotografica,
    HistorialIncidencia,
    Prioridad,
    SeguimientoIncidencia,
    TipoEventoHistorial,
)
from ..services import create_incident
from .helpers import photo_upload


class FollowupServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="followup-reporter")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="followup-direction")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.responsible_a = Usuario.objects.create_user(username="followup-responsible-a")
        cls.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.responsible_b = Usuario.objects.create_user(username="followup-responsible-b")
        cls.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.admin = Usuario.objects.create_user(username="followup-admin")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética Sprint 4")

    def setUp(self):
        self.media_dir = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_dir)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_dir, ignore_errors=True)

    def attention_incident(self, suffix=""):
        incident = create_incident(
            actor=self.reporter,
            title=f"Incidencia con seguimiento {suffix}",
            description="Descripción sintética para Sprint 4.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )
        incident = assign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        return start_attention(
            incident=incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )

    def add_followup(self, incident, *, actor=None, description="  Avance sintético realizado.  ", photos=()):
        return create_followup(
            incident=incident,
            actor=actor or self.responsible_a,
            description=description,
            photos=photos,
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=incident.responsable_id,
        )

    def stored_files(self):
        return sorted(
            os.path.join(root, name)
            for root, _dirs, files in os.walk(self.media_dir)
            for name in files
        )

    def test_zero_photos_creates_append_only_followup_history_and_sanitized_audit(self):
        incident = self.attention_incident("sin fotos")
        original_state = incident.estado
        original_attention = incident.atencion_iniciada_en

        followup = self.add_followup(incident)

        incident.refresh_from_db()
        self.assertEqual(followup.descripcion, "Avance sintético realizado.")
        self.assertEqual(followup.autor, self.responsible_a)
        self.assertEqual(followup.responsable_al_registrar, self.responsible_a)
        self.assertEqual(incident.estado, original_state)
        self.assertEqual(incident.atencion_iniciada_en, original_attention)
        self.assertEqual(followup.evidencias.count(), 0)
        history = incident.historial.get(tipo_evento=TipoEventoHistorial.SEGUIMIENTO_AGREGADO)
        self.assertEqual(history.cambios["seguimiento_id"], str(followup.pk))
        self.assertEqual(history.cambios["cantidad_evidencias"], 0)
        audit = AuditEvent.objects.get(action=AuditAction.INCIDENT_FOLLOWUP_ADDED)
        self.assertEqual(audit.metadata["seguimiento_id"], str(followup.pk))
        self.assertNotIn("Avance sintético", str(audit.metadata))

    def test_accepts_one_two_and_three_photos_and_links_each_to_followup(self):
        for count in (1, 2, 3):
            with self.subTest(count=count):
                incident = self.attention_incident(f"{count} fotos")
                photos = [photo_upload(f"avance-{count}-{index}.jpg") for index in range(count)]
                followup = self.add_followup(incident, photos=photos)
                self.assertEqual(followup.evidencias.count(), count)
                self.assertEqual(
                    incident.historial.filter(
                        tipo_evento=TipoEventoHistorial.EVIDENCIA_AGREGADA,
                        cambios__seguimiento_id=str(followup.pk),
                    ).count(),
                    count,
                )
                self.assertTrue(
                    all(
                        evidence.incidencia_id == incident.pk
                        and evidence.seguimiento_id == followup.pk
                        for evidence in followup.evidencias.all()
                    )
                )

    def test_fourth_photo_is_rejected_before_database_or_storage_changes(self):
        incident = self.attention_incident("cuatro fotos")
        with self.assertRaisesMessage(ValidationError, "máximo 3"):
            self.add_followup(
                incident,
                photos=[photo_upload(f"cuarta-{index}.jpg") for index in range(4)],
            )
        self.assertFalse(incident.seguimientos.exists())
        self.assertEqual(self.stored_files(), [])

    def test_invalid_photo_in_batch_rejects_everything(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        incident = self.attention_incident("archivo inválido")
        photos = [
            photo_upload("válida.jpg"),
            SimpleUploadedFile("falsa.jpg", b"no-es-imagen", "image/jpeg"),
        ]
        with self.assertRaisesMessage(ValidationError, "no contiene una fotografía válida"):
            self.add_followup(incident, photos=photos)
        self.assertFalse(incident.seguimientos.exists())
        self.assertEqual(self.stored_files(), [])

    def test_followup_photo_is_normalized_without_exif(self):
        incident = self.attention_incident("sin EXIF")
        followup = self.add_followup(
            incident,
            photos=[photo_upload("con-exif.jpg", with_exif=True, orientation=6)],
        )
        evidence = followup.evidencias.get()
        with evidence.archivo.open("rb") as stored, Image.open(stored) as image:
            self.assertEqual(len(image.getexif()), 0)

    def test_only_current_responsible_in_attention_can_create(self):
        incident = self.attention_incident("permisos")
        for actor in (self.responsible_b, self.direction, self.reporter, self.admin):
            with self.subTest(actor=actor.username), self.assertRaises(PermissionDenied):
                self.add_followup(incident, actor=actor)

        assigned = create_incident(
            actor=self.reporter,
            title="Aún asignada",
            description="No está en atención.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )
        assigned = assign_incident(
            incident=assigned,
            actor=self.direction,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        with self.assertRaisesMessage(ValidationError, "solo pueden registrarse"):
            create_followup(
                incident=assigned,
                actor=self.responsible_a,
                description="Intento anticipado.",
                photos=[],
                expected_state=EstadoIncidencia.ASIGNADA,
                expected_responsible_id=self.responsible_a.pk,
            )

    def test_description_is_required_and_limited_to_two_thousand_characters(self):
        incident = self.attention_incident("descripción")
        for description in (" ", "x" * 2001):
            with self.subTest(length=len(description)), self.assertRaises(ValidationError):
                self.add_followup(incident, description=description)
        accepted = self.add_followup(incident, description="x" * 2000)
        self.assertEqual(len(accepted.descripcion), 2000)

    def test_followup_is_append_only(self):
        followup = self.add_followup(self.attention_incident("inmutable"))
        followup.descripcion = "Intento de edición"
        with self.assertRaises(ValidationError):
            followup.save()
        with self.assertRaises(ValidationError):
            SeguimientoIncidencia.objects.filter(pk=followup.pk).update(descripcion="Cambio")
        with self.assertRaises(ValidationError):
            followup.delete()
        with self.assertRaises(ValidationError):
            SeguimientoIncidencia.objects.filter(pk=followup.pk).delete()

    def test_reassignment_preserves_followup_and_new_responsible_must_start(self):
        incident = self.attention_incident("reasignación")
        first = self.add_followup(incident)
        reassigned = reassign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible_b,
            reason="Cambio sintético de Responsable.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        first.refresh_from_db()
        self.assertEqual(first.responsable_al_registrar, self.responsible_a)
        with self.assertRaises(ValidationError):
            create_followup(
                incident=reassigned,
                actor=self.responsible_b,
                description="Aún no inicia.",
                photos=[],
                expected_state=EstadoIncidencia.ASIGNADA,
                expected_responsible_id=self.responsible_b.pk,
            )
        restarted = start_attention(
            incident=reassigned,
            actor=self.responsible_b,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_b.pk,
        )
        second = create_followup(
            incident=restarted,
            actor=self.responsible_b,
            description="Avance del nuevo Responsable.",
            photos=[],
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_b.pk,
        )
        self.assertEqual(second.responsable_al_registrar, self.responsible_b)
        self.assertEqual(incident.seguimientos.count(), 2)

    def test_evidence_cannot_reference_followup_from_another_incident(self):
        first_incident = self.attention_incident("primera")
        followup = self.add_followup(first_incident)
        second_incident = self.attention_incident("segunda")
        evidence = EvidenciaFotografica(
            incidencia=second_incident,
            seguimiento=followup,
            archivo="incidencias/sintetica.jpg",
            nombre_original="sintetica.jpg",
            tipo_mime="image/jpeg",
            formato_origen="JPEG",
            tamano_bytes=10,
            cargada_por=self.responsible_a,
        )
        with self.assertRaisesMessage(ValidationError, "misma incidencia"):
            evidence.save()

    def test_history_failure_rolls_back_followup_and_files(self):
        incident = self.attention_incident("rollback historial")
        original_history_count = HistorialIncidencia.objects.count()
        with patch(
            "apps.incidents.followups.HistorialIncidencia.objects.create",
            side_effect=RuntimeError("fallo sintético de historial"),
        ):
            with self.assertRaises(RuntimeError):
                self.add_followup(incident, photos=[photo_upload("historial.jpg")])
        self.assertFalse(incident.seguimientos.exists())
        self.assertEqual(HistorialIncidencia.objects.count(), original_history_count)
        self.assertEqual(self.stored_files(), [])

    def test_audit_failure_rolls_back_followup_history_evidence_and_file(self):
        incident = self.attention_incident("rollback auditoría")
        original_history_count = incident.historial.count()
        with patch(
            "apps.incidents.followups.record_event",
            side_effect=RuntimeError("fallo sintético de auditoría"),
        ):
            with self.assertRaises(RuntimeError):
                self.add_followup(incident, photos=[photo_upload("auditoria.jpg")])
        self.assertFalse(incident.seguimientos.exists())
        self.assertFalse(EvidenciaFotografica.objects.filter(incidencia=incident).exists())
        self.assertEqual(incident.historial.count(), original_history_count)
        self.assertEqual(self.stored_files(), [])

    def test_failure_on_second_evidence_event_cleans_all_files(self):
        incident = self.attention_incident("rollback lote")
        with patch(
            "apps.incidents.followups._record_evidence_events",
            side_effect=[None, RuntimeError("fallo en segunda evidencia")],
        ):
            with self.assertRaises(RuntimeError):
                self.add_followup(
                    incident,
                    photos=[photo_upload("uno.jpg"), photo_upload("dos.jpg")],
                )
        self.assertFalse(incident.seguimientos.exists())
        self.assertFalse(EvidenciaFotografica.objects.filter(incidencia=incident).exists())
        self.assertEqual(self.stored_files(), [])
