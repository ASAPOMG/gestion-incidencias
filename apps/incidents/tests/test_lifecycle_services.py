from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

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
    LifecycleConflict,
    assign_incident,
    available_actions,
    cancel_incident,
    close_incident,
    eligible_responsibles,
    reassign_incident,
    resolve_incident,
    return_to_attention,
    start_attention,
)
from ..models import EstadoIncidencia, HistorialIncidencia, Prioridad, TipoEventoHistorial
from ..services import create_incident


class LifecycleServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="reporter-s3", password="test")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="direction-s3", password="test")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.responsible_a = Usuario.objects.create_user(username="responsible-a", password="test")
        cls.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.responsible_b = Usuario.objects.create_user(username="responsible-b", password="test")
        cls.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.inactive_responsible = Usuario.objects.create_user(
            username="responsible-inactive", password="test", is_active=False
        )
        cls.inactive_responsible.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.admin = Usuario.objects.create_user(username="admin-s3", password="test")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética Sprint 3")

    def create_reported(self, suffix=""):
        return create_incident(
            actor=self.reporter,
            title=f"Incidencia de ciclo {suffix}",
            description="Descripción sintética de la incidencia.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )

    def assign(self, incident, responsible=None):
        return assign_incident(
            incident=incident,
            actor=self.direction,
            responsible=responsible or self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )

    def start(self, incident, responsible=None):
        responsible = responsible or self.responsible_a
        return start_attention(
            incident=incident,
            actor=responsible,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=responsible.pk,
        )

    def resolve(self, incident, responsible=None):
        responsible = responsible or self.responsible_a
        return resolve_incident(
            incident=incident,
            actor=responsible,
            resolution_summary="Se realizó una reparación sintética y se verificó su funcionamiento.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=responsible.pk,
        )

    def test_first_assignment_sets_current_data_history_and_sanitized_audit(self):
        incident = self.create_reported("asignación")

        assigned = self.assign(incident)

        self.assertEqual(assigned.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(assigned.responsable, self.responsible_a)
        self.assertIsNotNone(assigned.asignada_en)
        history = assigned.historial.get(tipo_evento=TipoEventoHistorial.ASIGNADA)
        self.assertEqual(history.actor, self.direction)
        self.assertEqual(history.cambios["responsable_nuevo_id"], self.responsible_a.pk)
        audit = AuditEvent.objects.get(action=AuditAction.INCIDENT_ASSIGNED)
        self.assertEqual(audit.metadata["historial_id"], history.pk)

    def test_only_active_members_of_responsible_group_are_eligible(self):
        self.assertIn(self.responsible_a, eligible_responsibles())
        self.assertNotIn(self.inactive_responsible, eligible_responsibles())
        self.assertNotIn(self.direction, eligible_responsibles())

        for invalid in (self.inactive_responsible, self.direction):
            with self.subTest(user=invalid.username):
                incident = self.create_reported(invalid.username)
                with self.assertRaises(ValidationError):
                    self.assign(incident, invalid)
                incident.refresh_from_db()
                self.assertEqual(incident.estado, EstadoIncidencia.REPORTADA)

    def test_non_direction_roles_cannot_assign_even_with_direct_service_call(self):
        incident = self.create_reported("sin permiso")
        with self.assertRaises(PermissionDenied):
            assign_incident(
                incident=incident,
                actor=self.reporter,
                responsible=self.responsible_a,
                expected_state=EstadoIncidencia.REPORTADA,
                expected_responsible_id=None,
            )

    def test_reassignment_preserves_first_assignment_and_records_both_users(self):
        incident = self.assign(self.create_reported("reasignación"))
        first_assigned_at = incident.asignada_en

        reassigned = reassign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible_b,
            reason="Redistribución sintética de carga.",
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )

        self.assertEqual(reassigned.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(reassigned.responsable, self.responsible_b)
        self.assertEqual(reassigned.asignada_en, first_assigned_at)
        history = reassigned.historial.get(tipo_evento=TipoEventoHistorial.REASIGNADA)
        self.assertEqual(history.cambios["responsable_anterior_id"], self.responsible_a.pk)
        self.assertEqual(history.cambios["responsable_nuevo_id"], self.responsible_b.pk)
        self.assertEqual(history.cambios["motivo"], "Redistribución sintética de carga.")
        audit = AuditEvent.objects.get(action=AuditAction.INCIDENT_REASSIGNED)
        self.assertNotIn("Redistribución", str(audit.metadata))

    def test_reassigning_attention_returns_to_assigned_and_keeps_first_attention(self):
        incident = self.start(self.assign(self.create_reported("atención reasignada")))
        first_attention_at = incident.atencion_iniciada_en

        reassigned = reassign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible_b,
            reason="Se requiere otra especialidad.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )

        self.assertEqual(reassigned.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(reassigned.atencion_iniciada_en, first_attention_at)
        restarted = self.start(reassigned, self.responsible_b)
        self.assertEqual(restarted.atencion_iniciada_en, first_attention_at)
        self.assertEqual(
            restarted.historial.filter(tipo_evento=TipoEventoHistorial.ATENCION_INICIADA).count(),
            2,
        )

    def test_only_current_responsible_can_start_and_resolve(self):
        incident = self.assign(self.create_reported("responsable actual"))
        with self.assertRaises(PermissionDenied):
            start_attention(
                incident=incident,
                actor=self.responsible_b,
                expected_state=EstadoIncidencia.ASIGNADA,
                expected_responsible_id=self.responsible_a.pk,
            )
        incident = self.start(incident)
        with self.assertRaises(PermissionDenied):
            resolve_incident(
                incident=incident,
                actor=self.responsible_b,
                resolution_summary="Intento ajeno.",
                expected_state=EstadoIncidencia.EN_ATENCION,
                expected_responsible_id=self.responsible_a.pk,
            )

    def test_resolution_requires_summary_and_audit_does_not_duplicate_it(self):
        incident = self.start(self.assign(self.create_reported("resolución")))
        with self.assertRaises(ValidationError):
            resolve_incident(
                incident=incident,
                actor=self.responsible_a,
                resolution_summary=" ",
                expected_state=EstadoIncidencia.EN_ATENCION,
                expected_responsible_id=self.responsible_a.pk,
            )

        resolved = self.resolve(incident)
        self.assertEqual(resolved.estado, EstadoIncidencia.RESUELTA)
        self.assertIsNotNone(resolved.resuelta_en)
        history = resolved.historial.get(tipo_evento=TipoEventoHistorial.RESUELTA)
        self.assertIn("reparación sintética", history.cambios["resumen_resolucion"])
        audit = AuditEvent.objects.get(action=AuditAction.INCIDENT_RESOLVED)
        self.assertNotIn("reparación sintética", str(audit.metadata))

    def test_return_to_attention_clears_current_resolution_but_keeps_history(self):
        resolved = self.resolve(self.start(self.assign(self.create_reported("devolución"))))
        first_attention_at = resolved.atencion_iniciada_en
        previous_resolution_at = resolved.resuelta_en

        returned = return_to_attention(
            incident=resolved,
            actor=self.direction,
            reason="La validación sintética detectó que la falla persiste.",
            expected_state=EstadoIncidencia.RESUELTA,
            expected_responsible_id=self.responsible_a.pk,
        )

        self.assertEqual(returned.estado, EstadoIncidencia.EN_ATENCION)
        self.assertIsNone(returned.resuelta_en)
        self.assertEqual(returned.atencion_iniciada_en, first_attention_at)
        history = returned.historial.get(tipo_evento=TipoEventoHistorial.DEVUELTA_A_ATENCION)
        self.assertEqual(history.cambios["resolucion_anterior_en"], previous_resolution_at.isoformat())

    def test_close_is_separate_from_resolution_and_terminal(self):
        resolved = self.resolve(self.start(self.assign(self.create_reported("cierre"))))
        closed = close_incident(
            incident=resolved,
            actor=self.direction,
            expected_state=EstadoIncidencia.RESUELTA,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.assertEqual(closed.estado, EstadoIncidencia.CERRADA)
        self.assertIsNotNone(closed.cerrada_en)
        with self.assertRaises(ValidationError):
            cancel_incident(
                incident=closed,
                actor=self.direction,
                reason="No debe permitirse.",
                expected_state=EstadoIncidencia.CERRADA,
                expected_responsible_id=self.responsible_a.pk,
            )

    def test_cancellation_is_allowed_only_before_resolution(self):
        reported = self.create_reported("cancel reportada")
        cancelled = cancel_incident(
            incident=reported,
            actor=self.direction,
            reason="Reporte sintético duplicado.",
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        self.assertEqual(cancelled.estado, EstadoIncidencia.CANCELADA)
        self.assertIsNotNone(cancelled.cancelada_en)
        self.assertIsNone(cancelled.responsable)

        assigned = self.assign(self.create_reported("cancel asignada"))
        assigned_at = assigned.asignada_en
        cancelled = cancel_incident(
            incident=assigned,
            actor=self.direction,
            reason="La incidencia ya no procede.",
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.assertEqual(cancelled.asignada_en, assigned_at)
        self.assertEqual(cancelled.responsable, self.responsible_a)

        attention = self.start(self.assign(self.create_reported("cancel atención")))
        cancelled = cancel_incident(
            incident=attention,
            actor=self.direction,
            reason="Se detiene el caso por una causa válida sintética.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.assertIsNotNone(cancelled.atencion_iniciada_en)

        resolved = self.resolve(self.start(self.assign(self.create_reported("no cancel resuelta"))))
        with self.assertRaisesMessage(ValidationError, "reportada, asignada o en atención"):
            cancel_incident(
                incident=resolved,
                actor=self.direction,
                reason="No debe aceptarse.",
                expected_state=EstadoIncidencia.RESUELTA,
                expected_responsible_id=self.responsible_a.pk,
            )
        resolved.refresh_from_db()
        self.assertEqual(resolved.estado, EstadoIncidencia.RESUELTA)
        self.assertIsNone(resolved.cancelada_en)

    def test_stale_preconditions_are_rejected_without_events(self):
        assigned = self.assign(self.create_reported("precondición"))
        history_count = HistorialIncidencia.objects.count()
        audit_count = AuditEvent.objects.count()
        with self.assertRaises(LifecycleConflict):
            start_attention(
                incident=assigned,
                actor=self.responsible_a,
                expected_state=EstadoIncidencia.REPORTADA,
                expected_responsible_id=None,
            )
        self.assertEqual(HistorialIncidencia.objects.count(), history_count)
        self.assertEqual(AuditEvent.objects.count(), audit_count)

    def test_history_failure_rolls_back_operational_change(self):
        incident = self.create_reported("rollback historial")
        with patch(
            "apps.incidents.lifecycle.HistorialIncidencia.objects.create",
            side_effect=RuntimeError("fallo sintético de historial"),
        ):
            with self.assertRaises(RuntimeError):
                self.assign(incident)
        incident.refresh_from_db()
        self.assertEqual(incident.estado, EstadoIncidencia.REPORTADA)
        self.assertIsNone(incident.responsable)
        self.assertIsNone(incident.asignada_en)

    def test_audit_failure_rolls_back_state_and_history(self):
        incident = self.assign(self.create_reported("rollback auditoría"))
        history_count = incident.historial.count()
        with patch("apps.incidents.lifecycle.record_event", side_effect=RuntimeError("fallo auditoría")):
            with self.assertRaises(RuntimeError):
                self.start(incident)
        incident.refresh_from_db()
        self.assertEqual(incident.estado, EstadoIncidencia.ASIGNADA)
        self.assertIsNone(incident.atencion_iniciada_en)
        self.assertEqual(incident.historial.count(), history_count)

    def test_database_constraints_reject_incoherent_state_or_dates(self):
        incident = self.create_reported("restricciones")
        with self.assertRaises(IntegrityError), transaction.atomic():
            type(incident).objects.filter(pk=incident.pk).update(estado=EstadoIncidencia.RESUELTA)

        resolved = self.resolve(self.start(self.assign(incident)))
        with self.assertRaises(IntegrityError), transaction.atomic():
            type(resolved).objects.filter(pk=resolved.pk).update(
                estado=EstadoIncidencia.CANCELADA,
                cancelada_en=resolved.resuelta_en,
            )

    def test_available_actions_matches_role_state_and_object(self):
        incident = self.create_reported("acciones")
        self.assertTrue(available_actions(self.direction, incident)["assign"])
        self.assertFalse(available_actions(self.admin, incident)["assign"])
        assigned = self.assign(incident)
        self.assertTrue(available_actions(self.responsible_a, assigned)["start_attention"])
        self.assertFalse(available_actions(self.responsible_b, assigned)["start_attention"])
        self.assertTrue(available_actions(self.direction, assigned)["reassign"])
