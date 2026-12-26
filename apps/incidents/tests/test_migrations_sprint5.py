from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class Sprint5MigrationCompatibilityTests(TransactionTestCase):
    migrate_from = [
        ("incidents", "0007_alter_historialincidencia_tipo_evento_and_more"),
        ("audit", "0004_alter_auditevent_action"),
    ]
    migrate_to = [
        ("incidents", "0008_alter_incidencia_options_and_more"),
        ("audit", "0005_alter_auditevent_action"),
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
        Historial = old_apps.get_model("incidents", "HistorialIncidencia")
        Seguimiento = old_apps.get_model("incidents", "SeguimientoIncidencia")
        AuditEvent = old_apps.get_model("audit", "AuditEvent")

        reporter = Usuario.objects.create(username="migracion-sprint-5-reportante")
        responsible = Usuario.objects.create(username="migracion-sprint-5-responsable")
        category = Categoria.objects.create(nombre="Categoría previa a Sprint 5", activa=True)
        root = Ubicacion.objects.create(nombre="Raíz previa a Sprint 5", activa=True)
        location = Ubicacion.objects.create(
            nombre="Ubicación previa a Sprint 5",
            padre_id=root.pk,
            activa=True,
        )
        now = timezone.now()
        incident = Incidencia.objects.create(
            folio="INC-2026-000905",
            titulo="Incidencia previa a Sprint 5",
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
        followup = Seguimiento.objects.create(
            incidencia_id=incident.pk,
            autor_id=responsible.pk,
            responsable_al_registrar_id=responsible.pk,
            descripcion="Seguimiento previo a Sprint 5.",
        )
        history = Historial.objects.create(
            incidencia_id=incident.pk,
            tipo_evento="SEGUIMIENTO_AGREGADO",
            actor_id=responsible.pk,
            resumen="Historial previo a Sprint 5",
            cambios={"seguimiento_id": str(followup.pk)},
        )
        audit = AuditEvent.objects.create(
            action="incident_followup_added",
            actor_id=responsible.pk,
            target_type="incidents.incidencia",
            target_id=str(incident.pk),
            summary="Auditoría previa a Sprint 5",
            metadata={"folio": incident.folio},
        )
        self.ids = {
            "incident": incident.pk,
            "reporter": reporter.pk,
            "responsible": responsible.pk,
            "category": category.pk,
            "location": location.pk,
            "followup": followup.pk,
            "history": history.pk,
            "audit": audit.pk,
        }
        self.executor = MigrationExecutor(connection)
        self.executor.migrate(self.migrate_to)

    def tearDown(self):
        MigrationExecutor(connection).migrate(self.migrate_to)
        super().tearDown()

    def test_sprint4_data_is_preserved_without_backfill_or_new_domain_fields(self):
        apps = self.executor.loader.project_state(self.migrate_to).apps
        Incidencia = apps.get_model("incidents", "Incidencia")
        Historial = apps.get_model("incidents", "HistorialIncidencia")
        Seguimiento = apps.get_model("incidents", "SeguimientoIncidencia")
        AuditEvent = apps.get_model("audit", "AuditEvent")

        incident = Incidencia.objects.get(pk=self.ids["incident"])
        self.assertEqual(incident.folio, "INC-2026-000905")
        self.assertEqual(incident.estado, "EN_ATENCION")
        self.assertEqual(incident.responsable_id, self.ids["responsible"])
        self.assertEqual(incident.categoria_id, self.ids["category"])
        self.assertEqual(incident.ubicacion_id, self.ids["location"])
        self.assertEqual(incident.prioridad, "ALTA")
        self.assertTrue(Seguimiento.objects.filter(pk=self.ids["followup"]).exists())
        self.assertTrue(Historial.objects.filter(pk=self.ids["history"]).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=self.ids["audit"]).exists())
