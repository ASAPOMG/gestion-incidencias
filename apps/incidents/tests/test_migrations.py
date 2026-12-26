from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.audit.models import AuditAction, AuditEvent


class OperationalCaptureMigrationTests(TransactionTestCase):
    migrate_from = [("incidents", "0001_initial")]
    migrate_to = [("incidents", "0004_operational_capture_constraints")]
    current_leaf = [
        ("incidents", "0008_alter_incidencia_options_and_more"),
        ("audit", "0005_alter_auditevent_action"),
    ]

    def setUp(self):
        super().setUp()
        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_from)
        old_apps = self.executor.loader.project_state(self.migrate_from).apps

        Usuario = old_apps.get_model("accounts", "Usuario")
        Categoria = old_apps.get_model("catalogs", "Categoria")
        Ubicacion = old_apps.get_model("catalogs", "Ubicacion")
        Incidencia = old_apps.get_model("incidents", "Incidencia")
        Evidencia = old_apps.get_model("incidents", "EvidenciaFotografica")
        Historial = old_apps.get_model("incidents", "HistorialIncidencia")

        self.user = Usuario.objects.create(username="migracion-sprint-2")
        category = Categoria.objects.create(nombre="Categoría sintética de migración", activa=True)
        location = Ubicacion.objects.create(nombre="Ubicación sintética de migración", activa=True)
        self.incident = Incidencia.objects.create(
            folio="INC-2026-000777",
            titulo="Registro previo al Sprint 2.1",
            descripcion="Debe conservar identidad y relaciones.",
            reportante_id=self.user.pk,
            categoria_id=category.pk,
            ubicacion_id=location.pk,
            prioridad="MEDIA",
            estado="REPORTADA",
        )
        self.evidence = Evidencia.objects.create(
            incidencia_id=self.incident.pk,
            archivo="incidencias/2026/08/evidencia-previa.png",
            nombre_original="evidencia-previa.png",
            tipo_mime="image/png",
            tamano_bytes=321,
            cargada_por_id=self.user.pk,
        )
        self.history = Historial.objects.create(
            incidencia_id=self.incident.pk,
            tipo_evento="CREADA",
            actor_id=self.user.pk,
            resumen="Incidencia creada antes del ajuste",
            cambios={"estado": "REPORTADA"},
        )
        self.audit = AuditEvent.objects.create(
            action=AuditAction.INCIDENT_CREATED,
            actor_id=self.user.pk,
            target_type="incidents.incidencia",
            target_id=str(self.incident.pk),
            summary="Evento previo conservado",
            metadata={"folio": self.incident.folio},
        )

        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_to)

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.current_leaf)
        super().tearDown()

    def test_forward_reverse_and_reapply_preserve_sprint_2_records(self):
        new_apps = self.executor.loader.project_state(self.migrate_to).apps
        Incidencia = new_apps.get_model("incidents", "Incidencia")
        Evidencia = new_apps.get_model("incidents", "EvidenciaFotografica")
        Historial = new_apps.get_model("incidents", "HistorialIncidencia")

        migrated = Incidencia.objects.get(pk=self.incident.pk)
        migrated_evidence = Evidencia.objects.get(pk=self.evidence.pk)
        self.assertEqual(migrated.folio, "INC-2026-000777")
        self.assertEqual(migrated.registrado_por_id, self.user.pk)
        self.assertEqual(migrated.reportante_usuario_id, self.user.pk)
        self.assertEqual(migrated.tipo_reportante, "USUARIO_AUTENTICADO")
        self.assertEqual(migrated.canal_origen, "SISTEMA")
        self.assertEqual(migrated_evidence.formato_origen, "PNG")
        self.assertEqual(migrated_evidence.archivo.name, "incidencias/2026/08/evidencia-previa.png")
        self.assertTrue(Historial.objects.filter(pk=self.history.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=self.audit.pk).exists())

        reverse_executor = MigrationExecutor(connection)
        reverse_executor.migrate(self.migrate_from)
        reverse_apps = reverse_executor.loader.project_state(self.migrate_from).apps
        OldIncidencia = reverse_apps.get_model("incidents", "Incidencia")
        self.assertEqual(
            OldIncidencia.objects.get(pk=self.incident.pk).reportante_id,
            self.user.pk,
        )

        reapply_executor = MigrationExecutor(connection)
        reapply_executor.migrate(self.migrate_to)
        reapplied_apps = reapply_executor.loader.project_state(self.migrate_to).apps
        ReappliedIncidencia = reapplied_apps.get_model("incidents", "Incidencia")
        reapplied = ReappliedIncidencia.objects.get(pk=self.incident.pk)
        self.assertEqual(reapplied.registrado_por_id, self.user.pk)
        self.assertEqual(reapplied.reportante_usuario_id, self.user.pk)
        self.assertEqual(reapplied.tipo_reportante, "USUARIO_AUTENTICADO")
