from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import Group
from django.db import close_old_connections, connections
from django.test import TransactionTestCase

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)
from apps.catalogs.models import Categoria, Ubicacion

from ..lifecycle import (
    LifecycleConflict,
    assign_incident,
    cancel_incident,
    close_incident,
    reassign_incident,
    resolve_incident,
    start_attention,
)
from ..models import EstadoIncidencia, Prioridad, TipoEventoHistorial
from ..reclassification import ClassificationConflict, review_classification
from ..services import create_incident


class ReclassificationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        synchronize_roles_and_permissions()
        self.reporter = Usuario.objects.create_user(username="concurrent-reporter-s5")
        self.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        self.direction_a = Usuario.objects.create_user(username="concurrent-direction-s5-a")
        self.direction_a.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        self.direction_b = Usuario.objects.create_user(username="concurrent-direction-s5-b")
        self.direction_b.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        self.responsible_a = Usuario.objects.create_user(username="concurrent-responsible-s5-a")
        self.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        self.responsible_b = Usuario.objects.create_user(username="concurrent-responsible-s5-b")
        self.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        self.category, _created = Categoria.objects.get_or_create(
            nombre="Infraestructura",
            defaults={"descripcion": "Categoría sintética", "activa": True},
        )
        self.category_b, _created = Categoria.objects.get_or_create(
            nombre="Mobiliario",
            defaults={"descripcion": "Categoría sintética", "activa": True},
        )
        self.location = Ubicacion.objects.create(nombre="Ubicación concurrente Sprint 5 A")
        self.location_b = Ubicacion.objects.create(nombre="Ubicación concurrente Sprint 5 B")

    def create_reported(self, suffix):
        return create_incident(
            actor=self.reporter,
            title=f"Carrera Sprint 5 {suffix}",
            description="Prueba sobre conexiones PostgreSQL independientes.",
            category=self.category,
            location=self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )

    def assign(self, incident):
        return assign_incident(
            incident=incident,
            actor=self.direction_a,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )

    def attention(self, incident):
        return start_attention(
            incident=incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )

    def resolved(self, incident):
        return resolve_incident(
            incident=incident,
            actor=self.responsible_a,
            resolution_summary="Resolución concurrente sintética.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )

    def _thread_result(self, label, callback):
        close_old_connections()
        try:
            callback()
            return f"ok:{label}"
        except (ClassificationConflict, LifecycleConflict):
            return f"conflict:{label}"
        finally:
            connections["default"].close()

    def _review_callback(self, incident, actor, barrier, *, category=None):
        def operation():
            current = type(incident).objects.get(pk=incident.pk)
            current_actor = Usuario.objects.get(pk=actor.pk)
            selected_category = Categoria.objects.get(pk=(category or self.category_b).pk)
            selected_location = Ubicacion.objects.get(pk=self.location_b.pk)
            barrier.wait(timeout=10)
            review_classification(
                incident=current,
                actor=current_actor,
                category=selected_category,
                location=selected_location,
                priority=Prioridad.ALTA,
                reason="Revisión concurrente sintética.",
                expected_state=incident.estado,
                expected_responsible_id=incident.responsable_id,
                expected_category_id=incident.categoria_id,
                expected_location_id=incident.ubicacion_id,
                expected_priority=incident.prioridad,
            )

        return operation

    def _run_race(self, incident, lifecycle_callback):
        barrier = Barrier(2)
        review = self._review_callback(incident, self.direction_b, barrier)

        def lifecycle_operation():
            barrier.wait(timeout=10)
            lifecycle_callback()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (
                pool.submit(self._thread_result, "review", review),
                pool.submit(self._thread_result, "lifecycle", lifecycle_operation),
            )
            results = {future.result(timeout=20) for future in futures}
        self.assertIn("ok:lifecycle", results)
        self.assertTrue(
            "ok:review" in results or "conflict:review" in results,
            results,
        )
        return results

    def test_two_reclassifications_from_same_snapshot_allow_exactly_one(self):
        incident = self.create_reported("doble revisión")
        barrier = Barrier(2)

        incident_pk = incident.pk
        expected_state = incident.estado
        expected_category_id = incident.categoria_id
        expected_location_id = incident.ubicacion_id
        expected_priority = incident.prioridad

        def worker(actor_pk, category_pk):
            def operation():
                current = type(incident).objects.get(pk=incident_pk)
                actor = Usuario.objects.get(pk=actor_pk)
                category = Categoria.objects.get(pk=category_pk)
                location = Ubicacion.objects.get(pk=self.location_b.pk)
                barrier.wait(timeout=10)
                review_classification(
                    incident=current,
                    actor=actor,
                    category=category,
                    location=location,
                    priority=Prioridad.ALTA,
                    reason="Doble revisión concurrente sintética.",
                    expected_state=expected_state,
                    expected_responsible_id=None,
                    expected_category_id=expected_category_id,
                    expected_location_id=expected_location_id,
                    expected_priority=expected_priority,
                )

            return self._thread_result(str(actor_pk), operation)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (
                pool.submit(worker, self.direction_a.pk, self.category_b.pk),
                pool.submit(worker, self.direction_b.pk, self.category.pk),
            )
            results = {future.result(timeout=20) for future in futures}
        self.assertEqual(len({item.split(":")[0] for item in results}), 2)
        incident.refresh_from_db()
        self.assertEqual(
            incident.historial.filter(
                tipo_evento=TipoEventoHistorial.CLASIFICACION_REVISADA
            ).count(),
            1,
        )

    def test_reclassification_vs_assignment_has_valid_serial_outcome(self):
        incident = self.create_reported("asignación")

        def lifecycle():
            assign_incident(
                incident=type(incident).objects.get(pk=incident.pk),
                actor=Usuario.objects.get(pk=self.direction_a.pk),
                responsible=Usuario.objects.get(pk=self.responsible_a.pk),
                expected_state=EstadoIncidencia.REPORTADA,
                expected_responsible_id=None,
            )

        self._run_race(incident, lifecycle)
        incident.refresh_from_db()
        self.assertEqual(incident.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(incident.responsable_id, self.responsible_a.pk)

    def test_reclassification_vs_reassignment_has_valid_serial_outcome(self):
        incident = self.assign(self.create_reported("reasignación"))

        def lifecycle():
            reassign_incident(
                incident=type(incident).objects.get(pk=incident.pk),
                actor=Usuario.objects.get(pk=self.direction_a.pk),
                responsible=Usuario.objects.get(pk=self.responsible_b.pk),
                reason="Reasignación concurrente sintética.",
                expected_state=EstadoIncidencia.ASIGNADA,
                expected_responsible_id=self.responsible_a.pk,
            )

        self._run_race(incident, lifecycle)
        incident.refresh_from_db()
        self.assertEqual(incident.responsable_id, self.responsible_b.pk)

    def test_reclassification_vs_resolution_has_valid_serial_outcome(self):
        incident = self.attention(self.assign(self.create_reported("resolución")))

        def lifecycle():
            resolve_incident(
                incident=type(incident).objects.get(pk=incident.pk),
                actor=Usuario.objects.get(pk=self.responsible_a.pk),
                resolution_summary="Resolución concurrente.",
                expected_state=EstadoIncidencia.EN_ATENCION,
                expected_responsible_id=self.responsible_a.pk,
            )

        self._run_race(incident, lifecycle)
        incident.refresh_from_db()
        self.assertEqual(incident.estado, EstadoIncidencia.RESUELTA)

    def test_reclassification_vs_close_has_valid_serial_outcome(self):
        incident = self.resolved(self.attention(self.assign(self.create_reported("cierre"))))

        def lifecycle():
            close_incident(
                incident=type(incident).objects.get(pk=incident.pk),
                actor=Usuario.objects.get(pk=self.direction_a.pk),
                expected_state=EstadoIncidencia.RESUELTA,
                expected_responsible_id=self.responsible_a.pk,
            )

        self._run_race(incident, lifecycle)
        incident.refresh_from_db()
        self.assertEqual(incident.estado, EstadoIncidencia.CERRADA)

    def test_reclassification_vs_cancel_has_valid_serial_outcome(self):
        incident = self.create_reported("cancelación")

        def lifecycle():
            cancel_incident(
                incident=type(incident).objects.get(pk=incident.pk),
                actor=Usuario.objects.get(pk=self.direction_a.pk),
                reason="Cancelación concurrente sintética.",
                expected_state=EstadoIncidencia.REPORTADA,
                expected_responsible_id=None,
            )

        self._run_race(incident, lifecycle)
        incident.refresh_from_db()
        self.assertEqual(incident.estado, EstadoIncidencia.CANCELADA)
