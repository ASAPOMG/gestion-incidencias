from datetime import datetime, timedelta

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)
from apps.catalogs.models import Categoria, Ubicacion

from ..dashboard import build_dashboard
from ..lifecycle import (
    assign_incident,
    cancel_incident,
    close_incident,
    resolve_incident,
    start_attention,
)
from ..models import EstadoIncidencia, Incidencia, Prioridad
from ..selectors import incidents_visible_to
from ..services import create_incident


class DashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="dashboard-reporter", password="test")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="dashboard-direction", password="test")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.admin = Usuario.objects.create_user(username="dashboard-admin", password="test")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.responsible = Usuario.objects.create_user(
            username="dashboard-responsible", password="test"
        )
        cls.responsible.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.other_category = Categoria.objects.get(nombre="Mobiliario")
        cls.root_location = Ubicacion.objects.create(nombre="Edificio sintético Sprint 5")
        cls.location = Ubicacion.objects.create(
            nombre="Aula sintética Sprint 5",
            padre=cls.root_location,
        )
        cls.other_location = Ubicacion.objects.create(
            nombre="Patio sintético Sprint 5"
        )

    def create_reported(self, suffix, *, category=None, location=None):
        return create_incident(
            actor=self.reporter,
            title=f"Incidencia dashboard {suffix}",
            description="Dato sintético para indicadores.",
            category=category or self.category,
            location=location or self.location,
            priority=Prioridad.MEDIA,
            photo=None,
        )

    def assign(self, incident):
        return assign_incident(
            incident=incident,
            actor=self.direction,
            responsible=self.responsible,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )

    def attention(self, incident):
        return start_attention(
            incident=incident,
            actor=self.responsible,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible.pk,
        )

    def resolve(self, incident):
        return resolve_incident(
            incident=incident,
            actor=self.responsible,
            resolution_summary="Resolución sintética del dashboard.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible.pk,
        )

    def build_six_states(self):
        reported = self.create_reported("reportada")
        assigned = self.assign(self.create_reported("asignada"))
        attention = self.attention(self.assign(self.create_reported("atención")))
        resolved = self.resolve(
            self.attention(self.assign(self.create_reported("resuelta", category=self.other_category)))
        )
        closed = self.resolve(
            self.attention(
                self.assign(
                    self.create_reported("cerrada", location=self.other_location)
                )
            )
        )
        closed = close_incident(
            incident=closed,
            actor=self.direction,
            expected_state=EstadoIncidencia.RESUELTA,
            expected_responsible_id=self.responsible.pk,
        )
        cancelled = self.create_reported("cancelada")
        cancelled = cancel_incident(
            incident=cancelled,
            actor=self.direction,
            reason="Cancelación sintética.",
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        return reported, assigned, attention, resolved, closed, cancelled

    def test_exact_counts_active_and_unassigned_formulas(self):
        self.build_six_states()
        data = build_dashboard(Incidencia.objects.all())
        self.assertEqual(
            data["counts"],
            {
                "total": 6,
                "active": 4,
                "unassigned": 1,
                "assigned": 1,
                "in_attention": 1,
                "resolved": 1,
                "closed": 1,
                "cancelled": 1,
            },
        )
        self.assertEqual([item["total"] for item in data["states"]], [1, 1, 1, 1, 1, 1])

    def test_distributions_use_current_category_and_exact_hierarchical_location(self):
        reported = self.create_reported("distribución")
        self.category.activa = False
        self.category.save(update_fields=("activa",))
        try:
            data = build_dashboard(Incidencia.objects.filter(pk=reported.pk))
            self.assertEqual(data["categories"][0]["categoria__nombre"], self.category.nombre)
            self.assertFalse(data["categories"][0]["categoria__activa"])
            self.assertEqual(
                data["locations"][0]["label"],
                "Edificio sintético Sprint 5 / Aula sintética Sprint 5",
            )
        finally:
            self.category.activa = True
            self.category.save(update_fields=("activa",))

    def test_period_is_inclusive_in_mexico_timezone_and_supports_open_bounds(self):
        inside = self.create_reported("dentro")
        outside = self.create_reported("fuera")
        current_tz = timezone.get_current_timezone()
        inside_at = timezone.make_aware(datetime(2026, 8, 15, 23, 59, 59), current_tz)
        outside_at = timezone.make_aware(datetime(2026, 8, 16, 0, 0, 0), current_tz)
        Incidencia.objects.filter(pk=inside.pk).update(reportada_en=inside_at)
        Incidencia.objects.filter(pk=outside.pk).update(reportada_en=outside_at)
        selected = build_dashboard(
            Incidencia.objects.all(),
            start_date=inside_at.date(),
            end_date=inside_at.date(),
        )
        self.assertEqual(selected["counts"]["total"], 1)
        self.assertEqual(
            build_dashboard(Incidencia.objects.all(), start_date=outside_at.date())["counts"]["total"],
            1,
        )
        self.assertEqual(
            build_dashboard(Incidencia.objects.all(), end_date=inside_at.date())["counts"]["total"],
            1,
        )

    def test_temporal_metrics_use_required_population_and_report_zero_duration(self):
        reported, assigned, attention, resolved, closed, _cancelled = self.build_six_states()
        base = timezone.now() - timedelta(days=5)
        Incidencia.objects.filter(pk=reported.pk).update(reportada_en=base)
        Incidencia.objects.filter(pk=assigned.pk).update(
            reportada_en=base,
            asignada_en=base + timedelta(hours=2),
        )
        Incidencia.objects.filter(pk=attention.pk).update(
            reportada_en=base,
            asignada_en=base,
            atencion_iniciada_en=base,
        )
        Incidencia.objects.filter(pk=resolved.pk).update(
            reportada_en=base,
            asignada_en=base + timedelta(hours=1),
            atencion_iniciada_en=base + timedelta(hours=3),
            resuelta_en=base + timedelta(hours=8),
        )
        Incidencia.objects.filter(pk=closed.pk).update(
            reportada_en=base,
            asignada_en=base + timedelta(hours=1),
            atencion_iniciada_en=base + timedelta(hours=3),
            resuelta_en=base + timedelta(hours=8),
            cerrada_en=base + timedelta(hours=10),
        )
        metrics = {
            item["key"]: item for item in build_dashboard(Incidencia.objects.all())["temporal_metrics"]
        }
        self.assertEqual(metrics["assignment"]["population"], 4)
        self.assertEqual(metrics["first_attention"]["population"], 3)
        self.assertEqual(metrics["resolution"]["population"], 2)
        self.assertEqual(metrics["resolution"]["average_hours"], 5.0)
        self.assertEqual(metrics["closure"]["population"], 1)
        self.assertEqual(metrics["closure"]["average_hours"], 10.0)
        self.assertEqual(
            build_dashboard(Incidencia.objects.filter(pk=attention.pk))["temporal_metrics"][1]["average_hours"],
            0.0,
        )

    def test_empty_dashboard_has_zero_cards_states_and_null_temporal_values(self):
        data = build_dashboard(Incidencia.objects.none())
        self.assertEqual(data["counts"]["total"], 0)
        self.assertEqual([item["total"] for item in data["states"]], [0, 0, 0, 0, 0, 0])
        self.assertTrue(all(item["average_hours"] is None for item in data["temporal_metrics"]))
        self.assertTrue(all(item["population"] == 0 for item in data["temporal_metrics"]))

    def test_direction_and_admin_can_view_but_operational_roles_cannot(self):
        incident = self.create_reported("permisos")
        url = reverse("incidents:dashboard")
        for actor in (self.direction, self.admin):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, incident.folio, count=0)
                self.assertContains(response, "Dashboard de incidencias")
                self.assertContains(response, "n=0")
        for actor in (self.reporter, self.responsible):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_invalid_period_does_not_render_misleading_metrics(self):
        self.client.force_login(self.direction)
        response = self.client.get(
            reverse("incidents:dashboard"),
            {"desde": "2026-08-20", "hasta": "2026-08-10"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "La fecha inicial no puede ser posterior")
        self.assertContains(response, "Corrija el periodo")
        self.assertNotContains(response, "Resumen del periodo")

    def test_dashboard_has_accessible_tables_and_local_progressive_enhancement(self):
        self.create_reported("accesibilidad")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("incidents:dashboard"))
        self.assertContains(response, "Las tablas son la representación autoritativa")
        self.assertContains(response, "<caption", html=False)
        self.assertContains(response, "aria-describedby=", html=False)
        self.assertContains(response, "vendor/chartjs/chart.umd.min.js")
        self.assertNotContains(response, "cdn")
        self.assertContains(response, "no son mediciones individuales de desempeño")

    def test_dashboard_selector_does_not_expand_scope(self):
        incident = self.create_reported("alcance")
        other_reporter = Usuario.objects.create_user(username="dashboard-other-reporter")
        scoped = incidents_visible_to(other_reporter)
        self.assertFalse(scoped.filter(pk=incident.pk).exists())
        self.assertEqual(build_dashboard(scoped)["counts"]["total"], 0)
