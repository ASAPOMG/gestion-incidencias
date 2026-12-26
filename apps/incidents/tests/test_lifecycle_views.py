from django.contrib.auth.models import Group
from django.test import TestCase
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

from ..lifecycle import assign_incident, resolve_incident, start_attention
from ..models import EstadoIncidencia, Prioridad, TipoEventoHistorial
from ..services import create_incident


class LifecycleViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="view-reporter", password="test")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="view-direction", password="test")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.responsible_a = Usuario.objects.create_user(username="view-responsible-a", password="test")
        cls.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.responsible_b = Usuario.objects.create_user(username="view-responsible-b", password="test")
        cls.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.inactive = Usuario.objects.create_user(
            username="view-inactive", password="test", is_active=False
        )
        cls.inactive.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.admin = Usuario.objects.create_user(username="view-admin", password="test")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética de interfaz Sprint 3")

    def setUp(self):
        self.incident = create_incident(
            actor=self.reporter,
            title="Incidencia sintética para interfaz",
            description="Descripción controlada.",
            category=self.category,
            location=self.location,
            priority=Prioridad.ALTA,
            photo=None,
        )

    def assign(self):
        self.incident = assign_incident(
            incident=self.incident,
            actor=self.direction,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        return self.incident

    def test_detail_shows_only_contextual_actions_for_direction(self):
        self.client.force_login(self.direction)
        response = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertContains(response, "Asignar Responsable")
        self.assertContains(response, "Cancelar incidencia")
        self.assertNotContains(response, "Iniciar atención")
        self.assertNotContains(response, "Marcar como resuelta")

        self.client.force_login(self.reporter)
        response = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertNotContains(response, "Acciones disponibles")

    def test_assignment_form_filters_candidates_and_post_assigns(self):
        self.client.force_login(self.direction)
        url = reverse("incidents:assign", args=[self.incident.folio])
        response = self.client.get(url)
        self.assertContains(response, self.responsible_a.username)
        self.assertContains(response, self.responsible_b.username)
        candidates = list(response.context["form"].fields["responsable"].queryset)
        self.assertNotIn(self.inactive, candidates)
        self.assertNotIn(self.direction, candidates)

        response = self.client.post(
            url,
            {
                "responsable": self.responsible_a.pk,
                "expected_state": EstadoIncidencia.REPORTADA,
                "expected_responsible_id": "",
                "estado": EstadoIncidencia.CERRADA,
            },
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[self.incident.folio]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(self.incident.responsable, self.responsible_a)

    def test_business_admin_cannot_use_operational_routes(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse("incidents:assign", args=[self.incident.folio])).status_code,
            403,
        )

    def test_responsible_actions_are_scoped_by_current_assignment_and_idor(self):
        self.assign()
        self.client.force_login(self.responsible_b)
        self.assertEqual(
            self.client.get(
                reverse("incidents:start-attention", args=[self.incident.folio])
            ).status_code,
            404,
        )

        self.client.force_login(self.responsible_a)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertContains(detail, "Iniciar atención")
        self.assertNotContains(detail, "Reasignar Responsable")
        response = self.client.post(
            reverse("incidents:start-attention", args=[self.incident.folio]),
            {
                "expected_state": EstadoIncidencia.ASIGNADA,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[self.incident.folio]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.EN_ATENCION)

    def test_resolution_requires_summary_and_then_offers_admin_validation(self):
        self.assign()
        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.client.force_login(self.responsible_a)
        url = reverse("incidents:resolve", args=[self.incident.folio])
        response = self.client.post(
            url,
            {
                "resumen_resolucion": "",
                "expected_state": EstadoIncidencia.EN_ATENCION,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Este campo es obligatorio")

        response = self.client.post(
            url,
            {
                "resumen_resolucion": "Resultado sintético verificado por el Responsable.",
                "expected_state": EstadoIncidencia.EN_ATENCION,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.RESUELTA)

        self.client.force_login(self.direction)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertContains(detail, "Validar y cerrar")
        self.assertContains(detail, "Devolver a atención")
        self.assertNotContains(detail, "Cancelar incidencia")

    def test_resolved_incident_cannot_be_cancelled_by_manipulated_post(self):
        self.assign()
        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.incident = resolve_incident(
            incident=self.incident,
            actor=self.responsible_a,
            resolution_summary="Resolución sintética.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.client.force_login(self.direction)
        url = reverse("incidents:cancel", args=[self.incident.folio])
        self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.post(
            url,
            {
                "motivo": "Intento manipulado.",
                "expected_state": EstadoIncidencia.RESUELTA,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "reportada, asignada o en atención")
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.RESUELTA)
        self.assertFalse(
            self.incident.historial.filter(tipo_evento=TipoEventoHistorial.CANCELADA).exists()
        )

    def test_stale_form_is_rejected_with_clear_message(self):
        self.assign()
        self.client.force_login(self.responsible_a)
        response = self.client.post(
            reverse("incidents:start-attention", args=[self.incident.folio]),
            {
                "expected_state": EstadoIncidencia.REPORTADA,
                "expected_responsible_id": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cambió mientras realizaba la operación")
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.ASIGNADA)

    def test_full_resolve_close_flow_has_no_cancel_action(self):
        self.assign()
        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.incident = resolve_incident(
            incident=self.incident,
            actor=self.responsible_a,
            resolution_summary="Atención terminada.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.client.force_login(self.direction)
        response = self.client.post(
            reverse("incidents:close", args=[self.incident.folio]),
            {
                "expected_state": EstadoIncidencia.RESUELTA,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[self.incident.folio]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.CERRADA)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertNotContains(detail, "Acciones disponibles")

    def test_reassignment_view_requires_reason_and_returns_attention_to_assigned(self):
        self.assign()
        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )
        first_attention_at = self.incident.atencion_iniciada_en
        self.client.force_login(self.direction)
        url = reverse("incidents:reassign", args=[self.incident.folio])
        response = self.client.post(
            url,
            {
                "responsable": self.responsible_b.pk,
                "motivo": "",
                "expected_state": EstadoIncidencia.EN_ATENCION,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Este campo es obligatorio")

        response = self.client.post(
            url,
            {
                "responsable": self.responsible_b.pk,
                "motivo": "Cambio sintético de especialidad.",
                "expected_state": EstadoIncidencia.EN_ATENCION,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[self.incident.folio]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(self.incident.responsable, self.responsible_b)
        self.assertEqual(self.incident.atencion_iniciada_en, first_attention_at)

    def test_return_view_requires_reason_and_restores_attention(self):
        self.assign()
        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.incident = resolve_incident(
            incident=self.incident,
            actor=self.responsible_a,
            resolution_summary="Resultado sujeto a validación.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.client.force_login(self.direction)
        response = self.client.post(
            reverse("incidents:return-attention", args=[self.incident.folio]),
            {
                "motivo": "La falla sintética continúa.",
                "expected_state": EstadoIncidencia.RESUELTA,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[self.incident.folio]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.EN_ATENCION)
        self.assertIsNone(self.incident.resuelta_en)

    def test_cancel_view_is_terminal_and_preserves_current_responsible(self):
        self.assign()
        self.client.force_login(self.direction)
        response = self.client.post(
            reverse("incidents:cancel", args=[self.incident.folio]),
            {
                "motivo": "Incidencia sintética que no debe continuar.",
                "expected_state": EstadoIncidencia.ASIGNADA,
                "expected_responsible_id": self.responsible_a.pk,
            },
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[self.incident.folio]))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.CANCELADA)
        self.assertEqual(self.incident.responsable, self.responsible_a)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertNotContains(detail, "Acciones disponibles")
