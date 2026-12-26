from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.urls import reverse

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

from ..lifecycle import (
    assign_incident,
    cancel_incident,
    close_incident,
    resolve_incident,
    start_attention,
)
from ..models import EstadoIncidencia, Prioridad, TipoEventoHistorial
from ..reclassification import ClassificationConflict, review_classification
from ..services import create_incident


class ReclassificationMixin:
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="reporter-s5", password="test")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="direction-s5", password="test")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.responsible = Usuario.objects.create_user(username="responsible-s5", password="test")
        cls.responsible.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.admin = Usuario.objects.create_user(username="admin-s5", password="test")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.new_category = Categoria.objects.get(nombre="Mobiliario")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética Sprint 5")
        cls.new_location = Ubicacion.objects.create(
            nombre="Espacio sintético reclasificado Sprint 5"
        )

    def create_reported(self, suffix=""):
        return create_incident(
            actor=self.reporter,
            title=f"Incidencia reclasificable {suffix}",
            description="Contenido sintético para Sprint 5.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )

    def advance_to(self, incident, state):
        if state == EstadoIncidencia.REPORTADA:
            return incident
        incident = assign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        if state == EstadoIncidencia.ASIGNADA:
            return incident
        incident = start_attention(
            incident=incident,
            actor=self.responsible,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible.pk,
        )
        if state == EstadoIncidencia.EN_ATENCION:
            return incident
        incident = resolve_incident(
            incident=incident,
            actor=self.responsible,
            resolution_summary="Resolución sintética para prueba.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible.pk,
        )
        if state == EstadoIncidencia.RESUELTA:
            return incident
        return close_incident(
            incident=incident,
            actor=self.direction,
            expected_state=EstadoIncidencia.RESUELTA,
            expected_responsible_id=self.responsible.pk,
        )

    def review(self, incident, **overrides):
        data = {
            "incident": incident,
            "actor": self.direction,
            "category": self.new_category,
            "location": self.new_location,
            "priority": Prioridad.ALTA,
            "reason": "Validación administrativa sintética.",
            "expected_state": incident.estado,
            "expected_responsible_id": incident.responsable_id,
            "expected_category_id": incident.categoria_id,
            "expected_location_id": incident.ubicacion_id,
            "expected_priority": incident.prioridad,
        }
        data.update(overrides)
        return review_classification(**data)


class ReclassificationServiceTests(ReclassificationMixin, TestCase):
    def test_confirmation_without_changes_records_business_history(self):
        incident = self.create_reported("confirmación")
        unchanged, history = self.review(
            incident,
            category=incident.categoria,
            location=incident.ubicacion,
            priority=incident.prioridad,
        )

        self.assertEqual(history.cambios["resultado"], "CONFIRMADA")
        self.assertEqual(history.cambios["campos_modificados"], [])
        self.assertEqual(unchanged.estado, EstadoIncidencia.REPORTADA)
        self.assertEqual(history.actor, self.direction)
        self.assertEqual(history.cambios["motivo"], "Validación administrativa sintética.")

    def test_modification_records_old_and_new_values_and_sanitized_audit(self):
        incident = self.create_reported("modificación")
        updated, history = self.review(incident)

        self.assertEqual(updated.categoria, self.new_category)
        self.assertEqual(updated.ubicacion, self.new_location)
        self.assertEqual(updated.prioridad, Prioridad.ALTA)
        self.assertEqual(history.tipo_evento, TipoEventoHistorial.CLASIFICACION_REVISADA)
        self.assertEqual(
            history.cambios["campos_modificados"],
            ["categoria", "ubicacion", "prioridad"],
        )
        self.assertEqual(history.cambios["categoria_anterior"]["id"], self.category.pk)
        self.assertEqual(history.cambios["categoria_nueva"]["id"], self.new_category.pk)
        audit = AuditEvent.objects.get(action=AuditAction.INCIDENT_CLASSIFICATION_REVIEWED)
        self.assertEqual(audit.metadata["historial_id"], history.pk)
        self.assertNotIn("Validación administrativa", str(audit.metadata))

    def test_all_four_active_states_are_allowed_and_terminal_states_are_rejected(self):
        for state in (
            EstadoIncidencia.REPORTADA,
            EstadoIncidencia.ASIGNADA,
            EstadoIncidencia.EN_ATENCION,
            EstadoIncidencia.RESUELTA,
        ):
            with self.subTest(state=state):
                incident = self.advance_to(self.create_reported(state), state)
                reviewed, _history = self.review(incident)
                self.assertEqual(reviewed.estado, state)

        closed = self.advance_to(self.create_reported("cerrada"), EstadoIncidencia.CERRADA)
        with self.assertRaisesMessage(ValidationError, "mientras la incidencia esté activa"):
            self.review(closed)
        cancelled = self.create_reported("cancelada")
        cancelled = cancel_incident(
            incident=cancelled,
            actor=self.direction,
            reason="Cancelación sintética terminal.",
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        with self.assertRaisesMessage(ValidationError, "mientras la incidencia esté activa"):
            self.review(cancelled)

    def test_non_direction_roles_are_rejected_by_direct_service_call(self):
        for actor in (self.reporter, self.responsible, self.admin):
            with self.subTest(actor=actor.username):
                incident = self.create_reported(actor.username)
                with self.assertRaises(PermissionDenied):
                    self.review(incident, actor=actor)

    def test_required_reason_invalid_priority_and_inactive_targets_are_rejected(self):
        incident = self.create_reported("validaciones")
        with self.assertRaises(ValidationError):
            self.review(incident, reason="   ")
        with self.assertRaises(ValidationError):
            self.review(incident, priority="MANIPULADA")

        inactive_category = Categoria.objects.create(nombre="Categoría sintética inactiva", activa=False)
        with self.assertRaises(ValidationError):
            self.review(incident, category=inactive_category)
        inactive_location = Ubicacion.objects.create(nombre="Ubicación sintética inactiva", activa=False)
        with self.assertRaises(ValidationError):
            self.review(incident, location=inactive_location)

    def test_current_inactive_catalog_values_can_be_confirmed(self):
        incident = self.create_reported("catálogo inactivo actual")
        self.category.activa = False
        self.category.save(update_fields=("activa",))
        self.location.activa = False
        self.location.save(update_fields=("activa",))
        try:
            reviewed, history = self.review(
                incident,
                category=self.category,
                location=self.location,
                priority=incident.prioridad,
            )
            self.assertEqual(history.cambios["resultado"], "CONFIRMADA")
            self.assertEqual(reviewed.categoria_id, self.category.pk)
        finally:
            self.category.activa = True
            self.category.save(update_fields=("activa",))
            self.location.activa = True
            self.location.save(update_fields=("activa",))

    def test_stale_classification_state_or_responsible_is_rejected_without_events(self):
        incident = self.create_reported("obsoleta")
        history_count = incident.historial.count()
        audit_count = AuditEvent.objects.count()
        for override in (
            {"expected_category_id": self.new_category.pk},
            {"expected_location_id": self.new_location.pk},
            {"expected_priority": Prioridad.CRITICA},
            {"expected_state": EstadoIncidencia.ASIGNADA},
            {"expected_responsible_id": self.responsible.pk},
        ):
            with self.subTest(override=override), self.assertRaises(ClassificationConflict):
                self.review(incident, **override)
        self.assertEqual(incident.historial.count(), history_count)
        self.assertEqual(AuditEvent.objects.count(), audit_count)

    def test_history_or_audit_failure_rolls_back_all_operational_fields(self):
        for target in (
            "apps.incidents.reclassification.HistorialIncidencia.objects.create",
            "apps.incidents.reclassification.record_event",
        ):
            with self.subTest(target=target):
                incident = self.create_reported(target)
                history_count = incident.historial.count()
                with patch(target, side_effect=RuntimeError("fallo sintético")):
                    with self.assertRaises(RuntimeError):
                        self.review(incident)
                incident.refresh_from_db()
                self.assertEqual(incident.categoria_id, self.category.pk)
                self.assertEqual(incident.ubicacion_id, self.location.pk)
                self.assertEqual(incident.prioridad, Prioridad.MEDIA)
                self.assertEqual(incident.historial.count(), history_count)


class ReclassificationViewTests(ReclassificationMixin, TestCase):
    def post_data(self, incident, **overrides):
        data = {
            "categoria": self.new_category.pk,
            "ubicacion": self.new_location.pk,
            "prioridad": Prioridad.ALTA,
            "motivo": "Revisión desde interfaz sintética.",
            "expected_state": incident.estado,
            "expected_responsible_id": incident.responsable_id or "",
            "expected_category_id": incident.categoria_id,
            "expected_location_id": incident.ubicacion_id,
            "expected_priority": incident.prioridad,
        }
        data.update(overrides)
        return data

    def test_direction_sees_contextual_button_and_can_review(self):
        incident = self.create_reported("vista")
        self.client.force_login(self.direction)
        detail = self.client.get(reverse("incidents:detail", args=[incident.folio]))
        self.assertContains(detail, "Revisar clasificación")
        response = self.client.post(
            reverse("incidents:reclassify", args=[incident.folio]),
            self.post_data(incident),
        )
        self.assertRedirects(response, reverse("incidents:detail", args=[incident.folio]))
        incident.refresh_from_db()
        self.assertEqual(incident.categoria_id, self.new_category.pk)

    def test_other_business_roles_are_forbidden_and_do_not_see_button(self):
        incident = self.create_reported("permisos vista")
        url = reverse("incidents:reclassify", args=[incident.folio])
        for actor in (self.reporter, self.responsible, self.admin):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                self.assertEqual(self.client.get(url).status_code, 403)
                if actor == self.reporter:
                    detail = self.client.get(reverse("incidents:detail", args=[incident.folio]))
                    self.assertNotContains(detail, "Revisar clasificación")

    def test_object_scope_prevents_idor_even_with_standalone_permission(self):
        limited = Usuario.objects.create_user(username="limited-reclass", password="test")
        limited.user_permissions.add(
            Permission.objects.get(codename="view_incidencia"),
            Permission.objects.get(codename="reclassify_incidencia"),
        )
        incident = self.create_reported("idor")
        self.client.force_login(limited)
        self.assertEqual(
            self.client.get(reverse("incidents:reclassify", args=[incident.folio])).status_code,
            404,
        )

    def test_manipulated_stale_post_is_rejected_without_change(self):
        incident = self.create_reported("post manipulado")
        self.client.force_login(self.direction)
        response = self.client.post(
            reverse("incidents:reclassify", args=[incident.folio]),
            self.post_data(incident, expected_priority=Prioridad.CRITICA, estado="CERRADA"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cambió mientras realizaba la revisión")
        incident.refresh_from_db()
        self.assertEqual(incident.prioridad, Prioridad.MEDIA)
        self.assertEqual(incident.estado, EstadoIncidencia.REPORTADA)

    def test_terminal_incident_route_returns_not_found(self):
        closed = self.advance_to(self.create_reported("terminal vista"), EstadoIncidencia.CERRADA)
        self.client.force_login(self.direction)
        self.assertEqual(
            self.client.get(reverse("incidents:reclassify", args=[closed.folio])).status_code,
            404,
        )

    def test_reclassification_post_requires_csrf_token(self):
        incident = self.create_reported("csrf")
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.direction)
        response = csrf_client.post(
            reverse("incidents:reclassify", args=[incident.folio]),
            self.post_data(incident),
        )
        self.assertEqual(response.status_code, 403)
        incident.refresh_from_db()
        self.assertEqual(incident.categoria_id, self.category.pk)
