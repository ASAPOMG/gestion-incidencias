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
    reassign_incident,
    start_attention,
)
from ..models import EstadoIncidencia, Prioridad, TipoEventoHistorial
from ..services import create_incident


class LifecycleConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        synchronize_roles_and_permissions()
        self.reporter = Usuario.objects.create_user(username="concurrent-reporter-s3")
        self.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        self.direction_a = Usuario.objects.create_user(username="concurrent-direction-a")
        self.direction_a.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        self.direction_b = Usuario.objects.create_user(username="concurrent-direction-b")
        self.direction_b.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        self.responsible_a = Usuario.objects.create_user(username="concurrent-responsible-a")
        self.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        self.responsible_b = Usuario.objects.create_user(username="concurrent-responsible-b")
        self.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        self.category, _created = Categoria.objects.get_or_create(
            nombre="Infraestructura",
            defaults={"descripcion": "Categoría sintética", "activa": True},
        )
        self.location = Ubicacion.objects.create(nombre="Ubicación sintética concurrente Sprint 3")
        self.incident = create_incident(
            actor=self.reporter,
            title="Incidencia concurrente Sprint 3",
            description="Prueba con conexiones PostgreSQL independientes.",
            category=self.category,
            location=self.location,
            priority=Prioridad.ALTA,
            photo=None,
        )

    def _thread_result(self, callback):
        close_old_connections()
        try:
            callback()
            return "ok"
        except LifecycleConflict:
            return "conflict"
        finally:
            connections["default"].close()

    def test_two_simultaneous_first_assignments_allow_exactly_one(self):
        barrier = Barrier(2)

        def worker(direction_pk, responsible_pk):
            def operation():
                actor = Usuario.objects.get(pk=direction_pk)
                responsible = Usuario.objects.get(pk=responsible_pk)
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                barrier.wait(timeout=10)
                assign_incident(
                    incident=incident,
                    actor=actor,
                    responsible=responsible,
                    expected_state=EstadoIncidencia.REPORTADA,
                    expected_responsible_id=None,
                )

            return self._thread_result(operation)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(
                pool.map(
                    lambda values: worker(*values),
                    (
                        (self.direction_a.pk, self.responsible_a.pk),
                        (self.direction_b.pk, self.responsible_b.pk),
                    ),
                )
            )

        self.assertEqual(results, ["conflict", "ok"])
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.ASIGNADA)
        self.assertIn(self.incident.responsable_id, (self.responsible_a.pk, self.responsible_b.pk))
        self.assertEqual(
            self.incident.historial.filter(tipo_evento=TipoEventoHistorial.ASIGNADA).count(),
            1,
        )

    def test_reassignment_and_start_from_same_snapshot_do_not_both_commit(self):
        assign_incident(
            incident=self.incident,
            actor=self.direction_a,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        barrier = Barrier(2)

        def reassign_worker():
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.direction_b.pk)
                responsible = Usuario.objects.get(pk=self.responsible_b.pk)
                barrier.wait(timeout=10)
                reassign_incident(
                    incident=incident,
                    actor=actor,
                    responsible=responsible,
                    reason="Reasignación concurrente sintética.",
                    expected_state=EstadoIncidencia.ASIGNADA,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._thread_result(operation)

        def start_worker():
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.responsible_a.pk)
                barrier.wait(timeout=10)
                start_attention(
                    incident=incident,
                    actor=actor,
                    expected_state=EstadoIncidencia.ASIGNADA,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._thread_result(operation)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (pool.submit(reassign_worker), pool.submit(start_worker))
            results = sorted(future.result(timeout=20) for future in futures)

        self.assertEqual(results, ["conflict", "ok"])
        self.incident.refresh_from_db()
        valid_results = (
            (EstadoIncidencia.ASIGNADA, self.responsible_b.pk),
            (EstadoIncidencia.EN_ATENCION, self.responsible_a.pk),
        )
        self.assertIn((self.incident.estado, self.incident.responsable_id), valid_results)
        concurrent_events = self.incident.historial.filter(
            tipo_evento__in=(
                TipoEventoHistorial.REASIGNADA,
                TipoEventoHistorial.ATENCION_INICIADA,
            )
        )
        self.assertEqual(concurrent_events.count(), 1)
