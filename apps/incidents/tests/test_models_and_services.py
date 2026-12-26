import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from PIL import Image

from apps.accounts.models import Usuario
from apps.accounts.roles import ROLE_REPORTANTE, synchronize_roles_and_permissions
from apps.audit.models import AuditAction, AuditEvent
from apps.catalogs.models import Categoria, Ubicacion

from ..models import (
    CanalOrigen,
    EstadoIncidencia,
    EvidenciaFotografica,
    FolioConsecutivo,
    FormatoOrigenEvidencia,
    HistorialIncidencia,
    Incidencia,
    Prioridad,
    TipoPersonaReportante,
    TipoEventoHistorial,
)
from ..forms import EvidenciaCreateForm, IncidenciaCreateForm, SeguimientoCreateForm
from ..services import add_evidence, create_incident
from .helpers import animated_webp_upload, photo_upload


class IncidentServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.user = Usuario.objects.create_user(username="service-reporter", password="Clave-Segura-2026")
        cls.user.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética de servicio")

    def setUp(self):
        self.media_dir = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_dir)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_dir, ignore_errors=True)

    def create_one(self, **kwargs):
        data = {
            "actor": self.user,
            "title": "Puerta con daño",
            "description": "La chapa no permite cerrar correctamente.",
            "category": self.category,
            "location": self.location,
            "priority": Prioridad.MEDIA,
            "photo": photo_upload(with_exif=True),
        }
        data.update(kwargs)
        return create_incident(**data)

    def test_creation_sets_controlled_fields_history_audit_and_photo(self):
        incident = self.create_one()
        evidence = incident.evidencias.get()

        self.assertRegex(incident.folio, r"^INC-\d{4}-000001$")
        self.assertEqual(incident.estado, EstadoIncidencia.REPORTADA)
        self.assertIsNone(incident.responsable)
        self.assertEqual(incident.registrado_por, self.user)
        self.assertEqual(incident.reportante_usuario, self.user)
        self.assertEqual(incident.tipo_reportante, TipoPersonaReportante.USUARIO_AUTENTICADO)
        self.assertEqual(incident.canal_origen, CanalOrigen.SISTEMA)
        self.assertEqual(incident.historial.count(), 2)
        self.assertTrue(
            incident.historial.filter(tipo_evento=TipoEventoHistorial.CREADA, actor=self.user).exists()
        )
        self.assertTrue(AuditEvent.objects.filter(action=AuditAction.INCIDENT_CREATED).exists())
        self.assertTrue(AuditEvent.objects.filter(action=AuditAction.INCIDENT_EVIDENCE_ADDED).exists())
        self.assertNotIn("Puerta con daño", str(AuditEvent.objects.latest("created_at").metadata))

        with evidence.archivo.open("rb") as stored:
            with Image.open(BytesIO(stored.read())) as image:
                self.assertEqual(len(image.getexif()), 0)

    def test_folio_is_annual_sequential_and_immutable(self):
        with patch("apps.incidents.services.timezone.localdate", return_value=date(2031, 1, 2)):
            first = self.create_one(photo=photo_upload("uno.jpg"))
            second = self.create_one(photo=photo_upload("dos.jpg"))
        self.assertEqual(first.folio, "INC-2031-000001")
        self.assertEqual(second.folio, "INC-2031-000002")

        first.folio = "INC-2031-999999"
        with self.assertRaises(ValidationError):
            first.save()
        with self.assertRaises(ValidationError):
            Incidencia.objects.filter(pk=first.pk).update(folio="INC-2031-999999")

    def test_incident_can_be_created_without_photo(self):
        incident = self.create_one(photo=None)
        self.assertEqual(incident.evidencias.count(), 0)
        self.assertEqual(incident.historial.count(), 1)
        self.assertEqual(incident.estado, EstadoIncidencia.REPORTADA)
        created_audit = AuditEvent.objects.get(action=AuditAction.INCIDENT_CREATED)
        self.assertFalse(created_audit.metadata["evidencia_inicial"])

    def test_invalid_file_leaves_no_partial_data(self):

        invalid = SimpleUploadedFile("falsa.jpg", b"no-es-imagen", content_type="image/jpeg")
        with self.assertRaises(ValidationError):
            self.create_one(photo=invalid)
        self.assertEqual(Incidencia.objects.count(), 0)

    def test_storage_file_is_removed_if_database_save_fails(self):
        with patch.object(EvidenciaFotografica, "save", side_effect=RuntimeError("fallo sintético")):
            with self.assertRaises(RuntimeError):
                self.create_one()
        self.assertEqual(Incidencia.objects.count(), 0)
        self.assertEqual([path for path in Path(self.media_dir).rglob("*") if path.is_file()], [])

    def test_inactive_catalog_values_are_rejected(self):
        self.category.activa = False
        self.category.save()
        with self.assertRaises(ValidationError):
            self.create_one()

    def test_content_is_authoritative_over_extension_and_declared_mime(self):
        mismatched = photo_upload("falsa.png", image_format="JPEG")
        mismatched.content_type = "application/octet-stream"
        incident = self.create_one(photo=mismatched)
        evidence = incident.evidencias.get()
        self.assertEqual(evidence.formato_origen, FormatoOrigenEvidencia.JPEG)
        self.assertEqual(evidence.tipo_mime, "image/jpeg")

    def test_oversized_file_is_rejected(self):
        valid_photo = photo_upload("grande.jpg")
        oversized = SimpleUploadedFile(
            "grande.jpg",
            valid_photo.read().ljust(5 * 1024 * 1024 + 1, b"\0"),
            content_type="image/jpeg",
        )
        with self.assertRaisesMessage(ValidationError, "supera el tamaño"):
            self.create_one(photo=oversized)

    def test_supported_mobile_formats_are_normalized_and_metadata_is_removed(self):
        cases = (
            ("foto.heic", "HEIF", FormatoOrigenEvidencia.HEIF),
            ("foto.webp", "WEBP", FormatoOrigenEvidencia.WEBP),
            ("foto.png", "PNG", FormatoOrigenEvidencia.PNG),
        )
        for filename, image_format, expected_source in cases:
            with self.subTest(image_format=image_format):
                incident = self.create_one(photo=photo_upload(filename, image_format=image_format))
                evidence = incident.evidencias.get()
                self.assertEqual(evidence.formato_origen, expected_source)
                self.assertEqual(evidence.tipo_mime, "image/jpeg")
                with evidence.archivo.open("rb") as stored:
                    with Image.open(BytesIO(stored.read())) as image:
                        self.assertEqual(image.format, "JPEG")
                        self.assertEqual(len(image.getexif()), 0)
                        self.assertNotIn("icc_profile", image.info)

    def test_orientation_is_applied_once_and_pixel_limit_is_enforced(self):
        incident = self.create_one(
            photo=photo_upload("orientada.jpg", with_exif=True, orientation=6)
        )
        evidence = incident.evidencias.get()
        with evidence.archivo.open("rb") as stored:
            with Image.open(BytesIO(stored.read())) as image:
                self.assertEqual(image.size, (48, 64))
                self.assertEqual(len(image.getexif()), 0)

        with override_settings(INCIDENT_IMAGE_MAX_PIXELS=100):
            with self.assertRaisesMessage(ValidationError, "resolución máxima permitida"):
                self.create_one(photo=photo_upload("demasiados.jpg"))

    def test_24mp_jpeg_and_heif_are_accepted_and_normalized_to_12mp(self):
        cases = (
            ("iphone-24mp.jpg", "JPEG", FormatoOrigenEvidencia.JPEG),
            ("iphone-24mp.heic", "HEIF", FormatoOrigenEvidencia.HEIF),
        )
        for filename, image_format, expected_source in cases:
            with self.subTest(image_format=image_format):
                upload = photo_upload(
                    filename,
                    image_format=image_format,
                    with_exif=True,
                    size=(5712, 4284),
                )
                self.assertLessEqual(upload.size, 5 * 1024 * 1024)

                incident = self.create_one(photo=upload)
                evidence = incident.evidencias.get()

                self.assertEqual(evidence.formato_origen, expected_source)
                self.assertLessEqual(evidence.tamano_bytes, 5 * 1024 * 1024)
                with evidence.archivo.open("rb") as stored:
                    with Image.open(BytesIO(stored.read())) as image:
                        self.assertEqual(image.size, (4000, 3000))
                        self.assertLessEqual(image.width * image.height, 12_000_000)
                        self.assertAlmostEqual(image.width / image.height, 4 / 3, places=3)
                        self.assertEqual(len(image.getexif()), 0)
                        self.assertNotIn("icc_profile", image.info)

    def test_images_over_25mp_and_48mp_are_rejected(self):
        cases = ((6000, 4200), (8000, 6000))
        for width, height in cases:
            with self.subTest(size=(width, height)):
                with self.assertRaisesMessage(
                    ValidationError,
                    "resolución máxima permitida de 25 MP",
                ):
                    self.create_one(
                        photo=photo_upload(
                            f"rechazada-{width}x{height}.jpg",
                            size=(width, height),
                        )
                    )

    def test_alpha_image_is_normalized_to_png_and_animated_webp_is_rejected(self):
        transparent = photo_upload(
            "transparente.webp",
            image_format="WEBP",
            mode="RGBA",
            color=(30, 100, 180, 80),
        )
        incident = self.create_one(photo=transparent)
        evidence = incident.evidencias.get()
        self.assertEqual(evidence.formato_origen, FormatoOrigenEvidencia.WEBP)
        self.assertEqual(evidence.tipo_mime, "image/png")

        with self.assertRaisesMessage(ValidationError, "animadas"):
            self.create_one(photo=animated_webp_upload())

    def test_all_photo_forms_disclose_the_same_input_limits(self):
        cases = (
            (IncidenciaCreateForm(), "fotografia"),
            (EvidenciaCreateForm(), "fotografia"),
            (SeguimientoCreateForm(), "fotografias"),
        )
        for form, field_name in cases:
            with self.subTest(form=form.__class__.__name__):
                help_text = form.fields[field_name].help_text
                self.assertIn("JPEG/JPG, PNG, HEIC/HEIF o WebP", help_text)
                self.assertIn("máximo 5 MiB", help_text)
                self.assertIn("25 MP de entrada", help_text)
                self.assertNotIn("20 MP", help_text)

    def test_external_reporter_and_minimal_personal_data(self):
        incident = self.create_one(
            reporter_is_self=False,
            reporter_type=TipoPersonaReportante.ALUMNO,
            reporter_name="Persona de prueba",
            source_channel=CanalOrigen.PRESENCIAL,
            photo=None,
        )
        self.assertEqual(incident.registrado_por, self.user)
        self.assertIsNone(incident.reportante_usuario)
        self.assertEqual(incident.tipo_reportante, TipoPersonaReportante.ALUMNO)
        self.assertEqual(incident.reportante_nombre, "Persona de prueba")
        self.assertEqual(incident.canal_origen, CanalOrigen.PRESENCIAL)
        audit_text = str(list(AuditEvent.objects.values_list("metadata", flat=True)))
        self.assertNotIn("Persona de prueba", audit_text)

    def test_reporter_database_constraint_rejects_incoherent_user_link(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Incidencia.objects.create(
                folio="INC-2099-999991",
                titulo="Inválida",
                descripcion="Relación incoherente",
                registrado_por=self.user,
                reportante_usuario=self.user,
                tipo_reportante=TipoPersonaReportante.ALUMNO,
                reportante_nombre="",
                canal_origen=CanalOrigen.PRESENCIAL,
                categoria=self.category,
                ubicacion=self.location,
                prioridad=Prioridad.MEDIA,
            )

    def test_later_evidence_creates_history_and_audit_without_changing_state(self):
        incident = self.create_one(photo=None)
        original_state = incident.estado
        evidence = add_evidence(
            incident=incident,
            actor=self.user,
            photo=photo_upload("posterior.webp", image_format="WEBP"),
        )
        incident.refresh_from_db()
        self.assertEqual(incident.estado, original_state)
        self.assertEqual(evidence.formato_origen, FormatoOrigenEvidencia.WEBP)
        self.assertTrue(
            incident.historial.filter(
                tipo_evento=TipoEventoHistorial.EVIDENCIA_AGREGADA,
                actor=self.user,
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditAction.INCIDENT_EVIDENCE_ADDED,
                target_id=str(evidence.pk),
            ).exists()
        )

    def test_history_is_append_only(self):
        incident = self.create_one()
        event = incident.historial.first()
        event.resumen = "Intento de modificación"
        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            HistorialIncidencia.objects.filter(pk=event.pk).delete()


class FirstAnnualFolioConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        synchronize_roles_and_permissions()
        self.user = Usuario.objects.create_user(username="concurrent-reporter", password="Clave-Segura-2026")
        self.user.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        self.category, _created = Categoria.objects.get_or_create(
            nombre="Infraestructura",
            defaults={"activa": True},
        )
        self.location = Ubicacion.objects.create(nombre="Ubicación sintética concurrente")
        self.media_dir = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_dir)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_dir, ignore_errors=True)
        super().tearDown()

    def test_first_counter_row_of_year_is_safe_under_concurrency(self):
        test_year = 2042
        FolioConsecutivo.objects.filter(anio=test_year).delete()
        barrier = Barrier(2)

        def worker(number):
            close_old_connections()
            actor = Usuario.objects.get(pk=self.user.pk)
            category = Categoria.objects.get(pk=self.category.pk)
            location = Ubicacion.objects.get(pk=self.location.pk)
            barrier.wait(timeout=10)
            try:
                with patch("apps.incidents.services.timezone.localdate", return_value=date(test_year, 1, 1)):
                    incident = create_incident(
                        actor=actor,
                        title=f"Incidencia concurrente {number}",
                        description="Prueba del primer contador anual.",
                        category=category,
                        location=location,
                        priority=Prioridad.ALTA,
                        photo=photo_upload(f"concurrente-{number}.jpg", color=(number * 30, 90, 140)),
                    )
                return incident.folio
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            folios = sorted(pool.map(worker, (1, 2)))

        self.assertEqual(folios, ["INC-2042-000001", "INC-2042-000002"])
        self.assertEqual(FolioConsecutivo.objects.get(anio=test_year).ultimo_numero, 2)
