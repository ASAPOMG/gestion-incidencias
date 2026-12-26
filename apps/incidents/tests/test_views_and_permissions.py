import shutil
import tempfile
from urllib.parse import parse_qs

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)
from apps.catalogs.models import Categoria, Ubicacion
from apps.audit.models import AuditAction, AuditEvent

from ..lifecycle import assign_incident
from ..models import CanalOrigen, EstadoIncidencia, Incidencia, Prioridad, TipoPersonaReportante
from ..services import create_incident
from .helpers import photo_upload


class IncidentViewPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter_a = Usuario.objects.create_user(username="reporter-a", password="Clave-Segura-2026")
        cls.reporter_a.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.reporter_b = Usuario.objects.create_user(username="reporter-b", password="Clave-Segura-2026")
        cls.reporter_b.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.responsible = Usuario.objects.create_user(username="responsible", password="Clave-Segura-2026")
        cls.responsible.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.direction = Usuario.objects.create_user(username="direction", password="Clave-Segura-2026")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.admin = Usuario.objects.create_user(username="business-admin", password="Clave-Segura-2026")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.no_role = Usuario.objects.create_user(username="no-role", password="Clave-Segura-2026")
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.other_category = Categoria.objects.get(nombre="Mobiliario")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética A")
        cls.other_location = Ubicacion.objects.create(nombre="Ubicación sintética B")

    def setUp(self):
        self.media_dir = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_dir)
        self.override.enable()
        self.incident_a = self.make_incident(
            self.reporter_a, "Puerta sintética", self.category, self.location, Prioridad.ALTA, "a.jpg"
        )
        self.incident_b = self.make_incident(
            self.reporter_b, "Silla sintética", self.other_category, self.other_location, Prioridad.BAJA, "b.jpg"
        )
        self.incident_b = assign_incident(
            incident=self.incident_b,
            actor=self.direction,
            responsible=self.responsible,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_dir, ignore_errors=True)

    def make_incident(self, actor, title, category, location, priority, filename):
        return create_incident(
            actor=actor,
            title=title,
            description=f"Descripción de {title}",
            category=category,
            location=location,
            priority=priority,
            photo=photo_upload(filename),
        )

    def test_anonymous_is_redirected_and_user_without_permission_is_forbidden(self):
        response = self.client.get(reverse("incidents:list"))
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.no_role)
        self.assertEqual(self.client.get(reverse("incidents:list")).status_code, 403)

    def test_reporter_sees_only_own_and_idor_returns_404(self):
        self.client.force_login(self.reporter_a)
        response = self.client.get(reverse("incidents:list"))
        self.assertContains(response, self.incident_a.folio)
        self.assertNotContains(response, self.incident_b.folio)
        self.assertEqual(
            self.client.get(reverse("incidents:detail", args=[self.incident_b.folio])).status_code,
            404,
        )

    def test_responsible_sees_assigned_but_not_unrelated(self):
        self.client.force_login(self.responsible)
        response = self.client.get(reverse("incidents:list"))
        self.assertContains(response, self.incident_b.folio)
        self.assertNotContains(response, self.incident_a.folio)

    def test_direction_and_administrator_see_all(self):
        for user in (self.direction, self.admin):
            self.client.force_login(user)
            response = self.client.get(reverse("incidents:list"))
            self.assertContains(response, self.incident_a.folio)
            self.assertContains(response, self.incident_b.folio)

    def test_administrator_cannot_register_by_default(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("incidents:create")).status_code, 403)

    def test_administrator_with_operational_role_can_register(self):
        self.admin.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("incidents:create")).status_code, 200)

    def test_operational_roles_can_open_registration_form(self):
        for user in (self.reporter_a, self.responsible, self.direction):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("incidents:create")).status_code, 200)

    def test_registration_allows_pending_photo_and_ignores_controlled_post_fields(self):
        self.client.force_login(self.reporter_a)
        count_before = Incidencia.objects.count()
        data = {
            "titulo": "Incidencia con evidencia pendiente",
            "descripcion": "Puede registrarse sin fotografía.",
            "categoria": self.category.pk,
            "ubicacion": self.location.pk,
            "prioridad": Prioridad.MEDIA,
            "modalidad_reportante": "PROPIO",
            "estado": "CERRADA",
            "reportante": self.reporter_b.pk,
            "registrado_por": self.reporter_b.pk,
        }
        response = self.client.post(reverse("incidents:create"), data)
        created = Incidencia.objects.exclude(pk__in=[self.incident_a.pk, self.incident_b.pk]).latest("pk")
        self.assertRedirects(response, reverse("incidents:detail", args=[created.folio]))
        self.assertEqual(Incidencia.objects.count(), count_before + 1)
        self.assertEqual(created.registrado_por, self.reporter_a)
        self.assertEqual(created.reportante_usuario, self.reporter_a)
        self.assertEqual(created.estado, "REPORTADA")
        self.assertFalse(created.evidencias.exists())

    def test_detail_describes_missing_photo_without_pending_vocabulary(self):
        incident = create_incident(
            actor=self.direction,
            title="Incidencia sin fotografía",
            description="Registro sintético para verificar vocabulario.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )
        self.client.force_login(self.direction)

        response = self.client.get(reverse("incidents:detail", args=[incident.folio]))

        self.assertContains(response, "Sin evidencia fotográfica.")
        self.assertNotContains(response, "Evidencia fotográfica pendiente")

    def test_registration_for_external_reporter(self):
        self.client.force_login(self.reporter_a)
        response = self.client.post(
            reverse("incidents:create"),
            {
                "titulo": "Reporte recibido presencialmente",
                "descripcion": "Una persona comunicó la falla en recepción.",
                "categoria": self.category.pk,
                "ubicacion": self.location.pk,
                "prioridad": Prioridad.MEDIA,
                "modalidad_reportante": "TERCERO",
                "tipo_reportante": TipoPersonaReportante.ALUMNO,
                "reportante_nombre": "Nombre sintético",
                "canal_origen": CanalOrigen.PRESENCIAL,
            },
        )
        created = Incidencia.objects.latest("pk")
        self.assertRedirects(response, reverse("incidents:detail", args=[created.folio]))
        self.assertEqual(created.registrado_por, self.reporter_a)
        self.assertIsNone(created.reportante_usuario)
        self.assertEqual(created.reportante_nombre, "Nombre sintético")
        self.assertContains(
            self.client.get(reverse("incidents:detail", args=[created.folio])),
            "Registrado por",
        )

    def test_invalid_photo_does_not_create_incident(self):
        self.client.force_login(self.reporter_a)
        count_before = Incidencia.objects.count()
        response = self.client.post(
            reverse("incidents:create"),
            {
                "titulo": "Archivo inválido",
                "descripcion": "No debe persistir.",
                "categoria": self.category.pk,
                "ubicacion": self.location.pk,
                "prioridad": Prioridad.MEDIA,
                "modalidad_reportante": "PROPIO",
                "fotografia": SimpleUploadedFile("falsa.jpg", b"contenido-no-imagen", "image/jpeg"),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "no contiene una fotografía válida")
        self.assertEqual(Incidencia.objects.count(), count_before)

    def test_photo_is_private_and_idor_is_blocked(self):
        evidence_a = self.incident_a.evidencias.get()
        self.client.force_login(self.reporter_a)
        own = self.client.get(reverse("incidents:evidence", args=[self.incident_a.folio, evidence_a.pk]))
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own["Cache-Control"], "private, no-store")
        self.assertEqual(own["X-Content-Type-Options"], "nosniff")

        evidence_b = self.incident_b.evidencias.get()
        self.assertEqual(
            self.client.get(reverse("incidents:evidence", args=[self.incident_b.folio, evidence_b.pk])).status_code,
            404,
        )
        self.assertEqual(self.client.get(f"/media/{evidence_a.archivo.name}").status_code, 404)

    def test_later_photo_upload_is_authorized_by_object_and_blocks_idor(self):
        pending = self.make_incident(
            self.reporter_a,
            "Sin fotografía inicial",
            self.category,
            self.location,
            Prioridad.MEDIA,
            "inicial.jpg",
        )
        pending.evidencias.all().delete()
        history_count = pending.historial.count()
        state = pending.estado

        self.client.force_login(self.reporter_b)
        blocked = self.client.post(
            reverse("incidents:evidence-create", args=[pending.folio]),
            {"fotografia": photo_upload("idor.jpg")},
        )
        self.assertEqual(blocked.status_code, 404)
        self.assertFalse(pending.evidencias.exists())

        self.client.force_login(self.reporter_a)
        response = self.client.post(
            reverse("incidents:evidence-create", args=[pending.folio]),
            {"fotografia": photo_upload("posterior.heic", image_format="HEIF")},
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[pending.folio]))
        pending.refresh_from_db()
        self.assertEqual(pending.estado, state)
        self.assertEqual(pending.historial.count(), history_count + 1)
        self.assertTrue(
            AuditEvent.objects.filter(action=AuditAction.INCIDENT_EVIDENCE_ADDED).exists()
        )

    def test_administrator_cannot_add_photo_without_operational_role(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(
                reverse("incidents:evidence-create", args=[self.incident_a.folio])
            ).status_code,
            403,
        )

    def test_filters_combine_without_leaking_scope(self):
        self.client.force_login(self.direction)
        response = self.client.get(
            reverse("incidents:list"),
            {"q": "Silla", "prioridad": Prioridad.BAJA, "categoria": self.other_category.pk},
        )
        self.assertContains(response, self.incident_b.folio)
        self.assertNotContains(response, self.incident_a.folio)

        self.client.force_login(self.reporter_a)
        response = self.client.get(reverse("incidents:list"), {"q": self.incident_b.folio})
        self.assertNotIn(self.incident_b, list(response.context["incidencias"]))

    def test_pagination_uses_spanish_parameter_and_preserves_search_and_filters(self):
        Incidencia.objects.bulk_create(
            [
                Incidencia(
                    folio=f"PAG-2096-{index:06d}",
                    titulo=f"Paginación regresión {index:02d}",
                    descripcion="Dato sintético para reproducir la paginación manual.",
                    registrado_por=self.reporter_a,
                    reportante_usuario=self.reporter_a,
                    tipo_reportante=TipoPersonaReportante.USUARIO_AUTENTICADO,
                    canal_origen=CanalOrigen.SISTEMA,
                    categoria=self.other_category,
                    ubicacion=self.other_location,
                    prioridad=Prioridad.MEDIA,
                    estado=EstadoIncidencia.REPORTADA,
                )
                for index in range(1, 46)
            ]
        )
        self.client.force_login(self.direction)
        filters = {
            "q": "Paginación regresión",
            "categoria": str(self.other_category.pk),
        }

        first = self.client.get(reverse("incidents:list"), filters)
        first_ids = {incident.pk for incident in first.context["incidencias"]}
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.context["page_obj"].number, 1)
        self.assertEqual(first.context["page_obj"].paginator.num_pages, 3)
        self.assertEqual(len(first.context["incidencias"]), 20)
        self.assertContains(first, "pagina=2")
        self.assertEqual(
            parse_qs(first.context["querystring"]),
            {"q": [filters["q"]], "categoria": [filters["categoria"]]},
        )

        second = self.client.get(
            reverse("incidents:list"),
            {**filters, "pagina": "2"},
        )
        second_ids = {incident.pk for incident in second.context["incidencias"]}
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.context["page_obj"].number, 2)
        self.assertEqual(len(second.context["incidencias"]), 20)
        self.assertTrue(first_ids.isdisjoint(second_ids))
        self.assertEqual(
            parse_qs(second.context["querystring"]),
            {"q": [filters["q"]], "categoria": [filters["categoria"]]},
        )

        last = self.client.get(
            reverse("incidents:list"),
            {**filters, "pagina": "3"},
        )
        self.assertEqual(last.status_code, 200)
        self.assertEqual(last.context["page_obj"].number, 3)
        self.assertEqual(len(last.context["incidencias"]), 5)

        outside_range = self.client.get(
            reverse("incidents:list"),
            {**filters, "pagina": "8"},
        )
        self.assertEqual(outside_range.status_code, 404)

    def test_evidence_and_operational_filters(self):
        without_photo = create_incident(
            actor=self.direction,
            title="Reporte por llamada sin fotografía",
            description="Evidencia pendiente.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            reporter_is_self=False,
            reporter_type=TipoPersonaReportante.DOCENTE,
            source_channel=CanalOrigen.LLAMADA,
            photo=None,
        )
        self.client.force_login(self.direction)
        response = self.client.get(
            reverse("incidents:list"),
            {
                "evidencia": "sin",
                "tipo_reportante": TipoPersonaReportante.DOCENTE,
                "canal_origen": CanalOrigen.LLAMADA,
            },
        )
        self.assertContains(response, without_photo.folio)
        self.assertNotContains(response, self.incident_a.folio)

    def test_generic_state_and_future_dashboard_routes_do_not_exist(self):
        self.client.force_login(self.direction)
        for path in (
            f"/incidencias/{self.incident_a.folio}/estado/",
            "/dashboard/",
        ):
            self.assertEqual(self.client.post(path).status_code, 404)
