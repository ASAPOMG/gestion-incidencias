from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class Sprint3MigrationCompatibilityTests(TransactionTestCase):
    current_leaf = [
        ("incidents", "0008_alter_incidencia_options_and_more"),
        ("audit", "0005_alter_auditevent_action"),
    ]
    migrate_from = [
        ("incidents", "0004_operational_capture_constraints"),
        ("audit", "0002_alter_auditevent_action"),
    ]
    migrate_to = [
        ("incidents", "0006_incidencia_inc_estado_responsable_coherente_and_more"),
        ("audit", "0003_alter_auditevent_action"),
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

        user = Usuario.objects.create(username="migracion-sprint-3")
        category = Categoria.objects.create(
            nombre="Categoría sintética previa a Sprint 3", activa=True
        )
        location = Ubicacion.objects.create(
            nombre="Ubicación sintética previa a Sprint 3", activa=True
        )
        incident = Incidencia.objects.create(
            folio="INC-2026-000903",
            titulo="Incidencia reportada previa a Sprint 3",
            descripcion="Debe conservar todos sus datos.",
            registrado_por_id=user.pk,
            reportante_usuario_id=user.pk,
            tipo_reportante="USUARIO_AUTENTICADO",
            reportante_nombre="",
            canal_origen="SISTEMA",
            categoria_id=category.pk,
            ubicacion_id=location.pk,
            prioridad="ALTA",
            estado="REPORTADA",
            responsable_id=None,
        )
        evidence = Evidencia.objects.create(
            incidencia_id=incident.pk,
            archivo="incidencias/2026/08/sprint3-previa.jpg",
            nombre_original="sprint3-previa.heic",
            tipo_mime="image/jpeg",
            formato_origen="HEIF",
            tamano_bytes=456,
            cargada_por_id=user.pk,
        )
        history = Historial.objects.create(
            incidencia_id=incident.pk,
            tipo_evento="CREADA",
            actor_id=user.pk,
            resumen="Evento previo a Sprint 3",
            cambios={"estado": "REPORTADA"},
        )
        audit = AuditEvent.objects.create(
            action="incident_created",
            actor_id=user.pk,
            target_type="incidents.incidencia",
            target_id=str(incident.pk),
            summary="Auditoría previa a Sprint 3",
            metadata={"folio": incident.folio},
        )
        self.ids = {
            "user": user.pk,
            "incident": incident.pk,
            "evidence": evidence.pk,
            "history": history.pk,
            "audit": audit.pk,
            "category": category.pk,
            "location": location.pk,
        }

        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_to)

    def tearDown(self):
        MigrationExecutor(connection).migrate(self.current_leaf)
        super().tearDown()

    def test_reported_sprint_2_1_record_is_preserved_with_null_lifecycle_dates(self):
        apps = self.executor.loader.project_state(self.migrate_to).apps
        Incidencia = apps.get_model("incidents", "Incidencia")
        Evidencia = apps.get_model("incidents", "EvidenciaFotografica")
        Historial = apps.get_model("incidents", "HistorialIncidencia")
        AuditEvent = apps.get_model("audit", "AuditEvent")

        incident = Incidencia.objects.get(pk=self.ids["incident"])
        self.assertEqual(incident.folio, "INC-2026-000903")
        self.assertEqual(incident.estado, "REPORTADA")
        self.assertEqual(incident.registrado_por_id, self.ids["user"])
        self.assertEqual(incident.reportante_usuario_id, self.ids["user"])
        self.assertEqual(incident.categoria_id, self.ids["category"])
        self.assertEqual(incident.ubicacion_id, self.ids["location"])
        self.assertIsNone(incident.responsable_id)
        self.assertIsNone(incident.asignada_en)
        self.assertIsNone(incident.atencion_iniciada_en)
        self.assertIsNone(incident.resuelta_en)
        self.assertIsNone(incident.cerrada_en)
        self.assertIsNone(incident.cancelada_en)
        self.assertTrue(Evidencia.objects.filter(pk=self.ids["evidence"]).exists())
        self.assertTrue(Historial.objects.filter(pk=self.ids["history"]).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=self.ids["audit"]).exists())
