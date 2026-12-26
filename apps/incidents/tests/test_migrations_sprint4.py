from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class Sprint4MigrationCompatibilityTests(TransactionTestCase):
    current_leaf = [
        ("incidents", "0008_alter_incidencia_options_and_more"),
        ("audit", "0005_alter_auditevent_action"),
    ]
    migrate_from = [
        ("incidents", "0006_incidencia_inc_estado_responsable_coherente_and_more"),
        ("audit", "0003_alter_auditevent_action"),
    ]
    migrate_to = [
        ("incidents", "0007_alter_historialincidencia_tipo_evento_and_more"),
        ("audit", "0004_alter_auditevent_action"),
    ]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps

        Usuario = old_apps.get_model("accounts", "Usuario")
        Categoria = old_apps.get_model("catalogs", "Categoria")
        Ubicacion = old_apps.get_model("catalogs", "Ubicacion")
        Incidencia = old_apps.get_model("incidents", "Incidencia")
        Evidencia = old_apps.get_model("incidents", "EvidenciaFotografica")
        Historial = old_apps.get_model("incidents", "HistorialIncidencia")
        AuditEvent = old_apps.get_model("audit", "AuditEvent")

        reporter = Usuario.objects.create(username="migracion-sprint-4-reportante")
        responsible = Usuario.objects.create(username="migracion-sprint-4-responsable")
        category = Categoria.objects.create(nombre="Categoría previa a Sprint 4", activa=True)
        location = Ubicacion.objects.create(nombre="Ubicación previa a Sprint 4", activa=True)
        now = timezone.now()
        incident = Incidencia.objects.create(
            folio="INC-2026-000904",
            titulo="Incidencia en atención previa a Sprint 4",
            descripcion="Todos sus datos deben conservarse.",
            registrado_por_id=reporter.pk,
            reportante_usuario_id=reporter.pk,
            tipo_reportante="USUARIO_AUTENTICADO",
            reportante_nombre="",
            canal_origen="SISTEMA",
            categoria_id=category.pk,
            ubicacion_id=location.pk,
            prioridad="ALTA",
            estado="EN_ATENCION",
            responsable_id=responsible.pk,
            asignada_en=now,
            atencion_iniciada_en=now,
        )
        evidence = Evidencia.objects.create(
            incidencia_id=incident.pk,
            archivo="incidencias/2026/08/sprint4-previa.jpg",
            nombre_original="sprint4-previa.heic",
            tipo_mime="image/jpeg",
            formato_origen="HEIF",
            tamano_bytes=789,
            cargada_por_id=reporter.pk,
        )
        history = Historial.objects.create(
            incidencia_id=incident.pk,
            tipo_evento="CREADA",
            actor_id=reporter.pk,
            resumen="Evento previo a Sprint 4",
            cambios={"estado": "REPORTADA"},
        )
        audit = AuditEvent.objects.create(
            action="incident_created",
            actor_id=reporter.pk,
            target_type="incidents.incidencia",
            target_id=str(incident.pk),
            summary="Auditoría previa a Sprint 4",
            metadata={"folio": incident.folio},
        )
        self.ids = {
            "incident": incident.pk,
            "evidence": evidence.pk,
            "history": history.pk,
            "audit": audit.pk,
            "reporter": reporter.pk,
            "category": category.pk,
            "location": location.pk,
        }

        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_to)

    def tearDown(self):
        MigrationExecutor(connection).migrate(self.current_leaf)
        super().tearDown()

    def test_sprint3_records_are_preserved_and_existing_evidence_has_no_followup(self):
        apps = self.executor.loader.project_state(self.migrate_to).apps
        Incidencia = apps.get_model("incidents", "Incidencia")
        Evidencia = apps.get_model("incidents", "EvidenciaFotografica")
        Historial = apps.get_model("incidents", "HistorialIncidencia")
        Seguimiento = apps.get_model("incidents", "SeguimientoIncidencia")
        AuditEvent = apps.get_model("audit", "AuditEvent")

        incident = Incidencia.objects.get(pk=self.ids["incident"])
        evidence = Evidencia.objects.get(pk=self.ids["evidence"])
        self.assertEqual(incident.folio, "INC-2026-000904")
        self.assertEqual(incident.estado, "EN_ATENCION")
        self.assertIsNotNone(incident.asignada_en)
        self.assertIsNotNone(incident.atencion_iniciada_en)
        self.assertEqual(incident.registrado_por_id, self.ids["reporter"])
        self.assertEqual(incident.categoria_id, self.ids["category"])
        self.assertEqual(incident.ubicacion_id, self.ids["location"])
        self.assertIsNone(evidence.seguimiento_id)
        self.assertTrue(Historial.objects.filter(pk=self.ids["history"]).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=self.ids["audit"]).exists())
        self.assertEqual(Seguimiento.objects.count(), 0)
