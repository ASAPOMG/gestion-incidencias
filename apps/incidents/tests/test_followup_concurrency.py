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

from ..followups import FollowupConflict, create_followup
from ..lifecycle import (
    LifecycleConflict,
    assign_incident,
    reassign_incident,
    resolve_incident,
    start_attention,
)
from ..models import EstadoIncidencia, Prioridad, TipoEventoHistorial
from ..services import create_incident


class FollowupConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        synchronize_roles_and_permissions()
        self.reporter = Usuario.objects.create_user(username="concurrent-followup-reporter")
        self.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        self.direction = Usuario.objects.create_user(username="concurrent-followup-direction")
        self.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        self.responsible_a = Usuario.objects.create_user(username="concurrent-followup-a")
        self.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        self.responsible_b = Usuario.objects.create_user(username="concurrent-followup-b")
        self.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        self.category, _created = Categoria.objects.get_or_create(
            nombre="Infraestructura",
            defaults={"activa": True},
        )
        self.location = Ubicacion.objects.create(nombre="Ubicación concurrente Sprint 4")
        incident = create_incident(
            actor=self.reporter,
            title="Concurrencia de seguimiento",
            description="Prueba con conexiones PostgreSQL independientes.",
            category=self.category,
            location=self.location,
            priority=Prioridad.ALTA,
            photo=None,
        )
        incident = assign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        self.incident = start_attention(
            incident=incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )

    def _run(self, callback):
        close_old_connections()
        try:
            callback()
            return "ok"
        except (FollowupConflict, LifecycleConflict):
            return "conflict"
        finally:
            connections["default"].close()

    def test_followup_and_reassignment_from_same_snapshot_remain_coherent(self):
        barrier = Barrier(2)

        def followup_worker():
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.responsible_a.pk)
                barrier.wait(timeout=10)
                create_followup(
                    incident=incident,
                    actor=actor,
                    description="Avance concurrente del Responsable anterior.",
                    photos=[],
                    expected_state=EstadoIncidencia.EN_ATENCION,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._run(operation)

        def reassign_worker():
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.direction.pk)
                responsible = Usuario.objects.get(pk=self.responsible_b.pk)
                barrier.wait(timeout=10)
                reassign_incident(
                    incident=incident,
                    actor=actor,
                    responsible=responsible,
                    reason="Reasignación concurrente controlada.",
                    expected_state=EstadoIncidencia.EN_ATENCION,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._run(operation)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (pool.submit(followup_worker), pool.submit(reassign_worker))
            results = [future.result(timeout=20) for future in futures]

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.ASIGNADA)
        self.assertEqual(self.incident.responsable_id, self.responsible_b.pk)
        self.assertIn(results, (["ok", "ok"], ["conflict", "ok"]))
        for followup in self.incident.seguimientos.all():
            self.assertEqual(followup.autor_id, self.responsible_a.pk)
            self.assertEqual(followup.responsable_al_registrar_id, self.responsible_a.pk)
        self.assertEqual(
            self.incident.historial.filter(tipo_evento=TipoEventoHistorial.REASIGNADA).count(),
            1,
        )

    def test_followup_and_resolution_from_same_snapshot_do_not_create_invalid_state(self):
        barrier = Barrier(2)

        def followup_worker():
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.responsible_a.pk)
                barrier.wait(timeout=10)
                create_followup(
                    incident=incident,
                    actor=actor,
                    description="Avance concurrente previo a resolución.",
                    photos=[],
                    expected_state=EstadoIncidencia.EN_ATENCION,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._run(operation)

        def resolve_worker():
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.responsible_a.pk)
                barrier.wait(timeout=10)
                resolve_incident(
                    incident=incident,
                    actor=actor,
                    resolution_summary="Resolución concurrente sintética.",
                    expected_state=EstadoIncidencia.EN_ATENCION,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._run(operation)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (pool.submit(followup_worker), pool.submit(resolve_worker))
            results = [future.result(timeout=20) for future in futures]

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.RESUELTA)
        self.assertIn(results, (["ok", "ok"], ["conflict", "ok"]))
        self.assertLessEqual(self.incident.seguimientos.count(), 1)
        self.assertEqual(
            self.incident.historial.filter(tipo_evento=TipoEventoHistorial.RESUELTA).count(),
            1,
        )

    def test_two_simultaneous_followups_are_both_preserved_in_order(self):
        barrier = Barrier(2)

        def worker(number):
            def operation():
                incident = type(self.incident).objects.get(pk=self.incident.pk)
                actor = Usuario.objects.get(pk=self.responsible_a.pk)
                barrier.wait(timeout=10)
                create_followup(
                    incident=incident,
                    actor=actor,
                    description=f"Avance concurrente {number}.",
                    photos=[],
                    expected_state=EstadoIncidencia.EN_ATENCION,
                    expected_responsible_id=self.responsible_a.pk,
                )

            return self._run(operation)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, (1, 2)))

        self.assertEqual(results, ["ok", "ok"])
        followups = list(self.incident.seguimientos.order_by("creado_en", "pk"))
        self.assertEqual(len(followups), 2)
        self.assertLessEqual(followups[0].creado_en, followups[1].creado_en)
