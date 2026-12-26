from datetime import timedelta

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)
from apps.audit.models import AuditEvent
from apps.catalogs.models import Categoria, Ubicacion

from ..dashboard import build_dashboard
from ..lifecycle import assign_incident
from ..models import (
    EstadoIncidencia,
    EvidenciaFotografica,
    FormatoOrigenEvidencia,
    HistorialIncidencia,
    Incidencia,
    Prioridad,
    SeguimientoIncidencia,
    TipoEventoHistorial,
)
from ..services import create_incident


class PdfReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(
            username="pdf-reporter",
            password="test",
            first_name="Persona",
            last_name="Reportante",
        )
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.other_reporter = Usuario.objects.create_user(
            username="pdf-other-reporter",
            password="test",
            first_name="NombreSecreto",
            last_name="PDF",
        )
        cls.other_reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.responsible = Usuario.objects.create_user(
            username="pdf-responsible",
            password="test",
            first_name="Responsable",
            last_name="Actual",
        )
        cls.responsible.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.direction = Usuario.objects.create_user(username="pdf-direction", password="test")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.admin = Usuario.objects.create_user(username="pdf-admin", password="test")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.no_role = Usuario.objects.create_user(username="pdf-no-role", password="test")
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicacion sintetica PDF")
        cls.incident = create_incident(
            actor=cls.reporter,
            title="Incidente PDF autorizado",
            description="Descripcion institucional visible solamente en informe individual.",
            category=cls.category,
            location=cls.location,
            priority=Prioridad.ALTA,
            photo=None,
        )
        cls.assigned = create_incident(
            actor=cls.other_reporter,
            title="Incidente asignado PDF",
            description="NarrativaSecretaAdministrativa",
            category=cls.category,
            location=cls.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )
        cls.assigned = assign_incident(
            incident=cls.assigned,
            actor=cls.direction,
            responsible=cls.responsible,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        SeguimientoIncidencia.objects.create(
            incidencia=cls.assigned,
            autor=cls.responsible,
            responsable_al_registrar=cls.responsible,
            descripcion="Actividad sintetica documentada para el PDF.",
        )
        EvidenciaFotografica.objects.create(
            incidencia=cls.assigned,
            archivo="incidencias/2026/10/private-secret.jpg",
            nombre_original="fotografia-privada-original.jpg",
            tipo_mime="image/jpeg",
            formato_origen=FormatoOrigenEvidencia.JPEG,
            tamano_bytes=128,
            cargada_por=cls.other_reporter,
        )

    def test_anonymous_redirects_and_user_without_permission_is_forbidden(self):
        individual = reverse("incidents:detail-pdf", args=[self.incident.folio])
        dashboard = reverse("incidents:dashboard-pdf")
        for url in (individual, dashboard):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("accounts:login"), response["Location"])

        self.client.force_login(self.no_role)
        self.assertEqual(self.client.get(individual).status_code, 403)
        self.assertEqual(self.client.get(dashboard).status_code, 403)

    def test_reporter_scope_and_idor_are_enforced_with_404(self):
        self.client.force_login(self.reporter)
        own = self.client.get(reverse("incidents:detail-pdf", args=[self.incident.folio]))
        foreign = self.client.get(reverse("incidents:detail-pdf", args=[self.assigned.folio]))
        self.assertEqual(own.status_code, 200)
        self.assertEqual(foreign.status_code, 404)

    def test_current_responsible_can_download_assigned_but_not_unrelated(self):
        self.client.force_login(self.responsible)
        assigned = self.client.get(reverse("incidents:detail-pdf", args=[self.assigned.folio]))
        unrelated = self.client.get(reverse("incidents:detail-pdf", args=[self.incident.folio]))
        self.assertEqual(assigned.status_code, 200)
        self.assertEqual(unrelated.status_code, 404)

    def test_direction_and_admin_can_download_visible_incidents_and_dashboard(self):
        for actor in (self.direction, self.admin):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                self.assertEqual(
                    self.client.get(
                        reverse("incidents:detail-pdf", args=[self.incident.folio])
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.get(reverse("incidents:dashboard-pdf")).status_code,
                    200,
                )

    def test_individual_pdf_headers_content_and_private_evidence_exclusion(self):
        self.client.force_login(self.direction)
        response = self.client.get(reverse("incidents:detail-pdf", args=[self.assigned.folio]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="informe-{self.assigned.folio}.pdf"',
        )
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn(self.assigned.folio.encode(), response.content)
        self.assertIn(b"Actividad sintetica documentada", response.content)
        self.assertNotIn(b"private-secret.jpg", response.content)
        self.assertNotIn(b"fotografia-privada-original.jpg", response.content)
        self.assertNotIn(b"incidencias/2026/10", response.content)

    def test_dashboard_pdf_uses_approved_period_and_contains_only_aggregates(self):
        old = timezone.now() - timedelta(days=20)
        Incidencia.objects.filter(pk=self.incident.pk).update(reportada_en=old)
        expected = build_dashboard(
            Incidencia.objects.all(),
            start_date=timezone.localdate(),
            end_date=timezone.localdate(),
        )
        self.assertEqual(expected["counts"]["total"], 1)

        self.client.force_login(self.direction)
        today = timezone.localdate().isoformat()
        response = self.client.get(
            reverse("incidents:dashboard-pdf"),
            {"desde": today, "hasta": today},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn(b"Informe administrativo de incidencias", response.content)
        self.assertIn(b"Total", response.content)
        self.assertNotIn(b"NombreSecreto", response.content)
        self.assertNotIn(b"NarrativaSecretaAdministrativa", response.content)
        self.assertNotIn(self.assigned.folio.encode(), response.content)
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_invalid_dashboard_period_returns_400_without_pdf(self):
        self.client.force_login(self.direction)
        response = self.client.get(
            reverse("incidents:dashboard-pdf"),
            {"desde": "2026-10-20", "hasta": "2026-10-01"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotEqual(response["Content-Type"], "application/pdf")

    def test_long_followups_and_history_create_a_multipage_document(self):
        for index in range(18):
            SeguimientoIncidencia.objects.create(
                incidencia=self.assigned,
                autor=self.responsible,
                responsable_al_registrar=self.responsible,
                descripcion=(f"Actividad extensa {index}. " + "Detalle operativo " * 35),
            )
            HistorialIncidencia.objects.create(
                incidencia=self.assigned,
                tipo_evento=TipoEventoHistorial.SEGUIMIENTO_AGREGADO,
                actor=self.responsible,
                resumen=f"Seguimiento sintetico extenso {index}",
                cambios={"motivo": "Motivo descriptivo para validar el salto de pagina."},
            )
        self.client.force_login(self.direction)
        response = self.client.get(reverse("incidents:detail-pdf", args=[self.assigned.folio]))
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.content.count(b"/Type /Page"), 2)
        self.assertIn(b"Seguimiento sintetico extenso 17", response.content)

    def test_pdf_requests_do_not_write_domain_or_audit_records(self):
        self.client.force_login(self.direction)
        before = {
            "incidents": Incidencia.objects.count(),
            "history": HistorialIncidencia.objects.count(),
            "followups": SeguimientoIncidencia.objects.count(),
            "evidence": EvidenciaFotografica.objects.count(),
            "audit": AuditEvent.objects.count(),
        }
        self.assertEqual(
            self.client.get(reverse("incidents:detail-pdf", args=[self.assigned.folio])).status_code,
            200,
        )
        self.assertEqual(self.client.get(reverse("incidents:dashboard-pdf")).status_code, 200)
        self.assertEqual(
            {
                "incidents": Incidencia.objects.count(),
                "history": HistorialIncidencia.objects.count(),
                "followups": SeguimientoIncidencia.objects.count(),
                "evidence": EvidenciaFotografica.objects.count(),
                "audit": AuditEvent.objects.count(),
            },
            before,
        )

    def test_existing_pages_offer_pdf_actions_without_exposing_dashboard_to_reporter(self):
        self.client.force_login(self.reporter)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertContains(detail, "Descargar informe PDF")
        self.assertContains(detail, reverse("incidents:detail-pdf", args=[self.incident.folio]))
        self.assertEqual(self.client.get(reverse("incidents:dashboard")).status_code, 403)

        self.client.force_login(self.direction)
        dashboard = self.client.get(reverse("incidents:dashboard"))
        self.assertContains(dashboard, "Descargar informe PDF")
        self.assertContains(dashboard, reverse("incidents:dashboard-pdf"))
