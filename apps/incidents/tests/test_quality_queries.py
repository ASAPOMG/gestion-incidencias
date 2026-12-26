import uuid

from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import Usuario
from apps.accounts.roles import ROLE_DIRECCION, ROLE_REPORTANTE, synchronize_roles_and_permissions
from apps.catalogs.models import Categoria, Ubicacion

from ..dashboard import build_dashboard
from ..models import (
    CanalOrigen,
    EstadoIncidencia,
    EvidenciaFotografica,
    FormatoOrigenEvidencia,
    HistorialIncidencia,
    Incidencia,
    Prioridad,
    SeguimientoIncidencia,
    TipoEventoHistorial,
    TipoPersonaReportante,
)
from ..selectors import incidents_visible_to


class QualityQueryBudgetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="quality-reporter", password="test")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="quality-direction", password="test")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética presupuesto SQL")
        cls.incidents = [cls.create_incident(index) for index in range(25)]

    @classmethod
    def create_incident(cls, index):
        return Incidencia.objects.create(
            folio=f"SQL-2026-{index + 1:06d}",
            titulo=f"Incidencia sintética SQL {index}",
            descripcion="Verificación de presupuesto de consultas.",
            registrado_por=cls.reporter,
            reportante_usuario=cls.reporter,
            tipo_reportante=TipoPersonaReportante.USUARIO_AUTENTICADO,
            canal_origen=CanalOrigen.SISTEMA,
            categoria=cls.category,
            ubicacion=cls.location,
            prioridad=Prioridad.MEDIA,
            estado=EstadoIncidencia.REPORTADA,
        )

    def test_dashboard_builder_keeps_the_approved_nine_query_budget(self):
        with CaptureQueriesContext(connection) as queries:
            data = build_dashboard(Incidencia.objects.all())
        self.assertEqual(data["counts"]["total"], 25)
        self.assertLessEqual(len(queries), 9)

    def test_list_selector_does_not_add_queries_per_incident(self):
        self.direction.get_all_permissions()
        with CaptureQueriesContext(connection) as small_queries:
            list(incidents_visible_to(self.direction).filter(pk=self.incidents[0].pk))
        with CaptureQueriesContext(connection) as page_queries:
            rows = list(incidents_visible_to(self.direction)[:20])
        self.assertEqual(len(rows), 20)
        self.assertLessEqual(len(page_queries), len(small_queries) + 1)

    def _detail_query_count(self, incident):
        queryset = incidents_visible_to(self.direction).prefetch_related(
            "evidencias",
            "historial__actor",
            "seguimientos__autor",
            "seguimientos__responsable_al_registrar",
            "seguimientos__evidencias",
        )
        with CaptureQueriesContext(connection) as queries:
            loaded = queryset.get(pk=incident.pk)
            list(loaded.evidencias.all())
            list(loaded.historial.all())
            for followup in loaded.seguimientos.all():
                followup.autor.username
                followup.responsable_al_registrar.username
                list(followup.evidencias.all())
        return len(queries)

    def test_detail_prefetch_count_is_stable_with_multiple_related_rows(self):
        empty_count = self._detail_query_count(self.incidents[0])
        incident = self.incidents[1]
        incident.estado = EstadoIncidencia.EN_ATENCION
        incident.responsable = self.reporter
        incident.asignada_en = incident.reportada_en
        incident.atencion_iniciada_en = incident.reportada_en
        incident.save(
            update_fields=(
                "estado",
                "responsable",
                "asignada_en",
                "atencion_iniciada_en",
                "actualizada_en",
            )
        )
        for index in range(12):
            HistorialIncidencia.objects.create(
                incidencia=incident,
                tipo_evento=TipoEventoHistorial.SEGUIMIENTO_AGREGADO,
                actor=self.reporter,
                resumen=f"Historial {index}",
            )
            followup = SeguimientoIncidencia.objects.create(
                incidencia=incident,
                autor=self.reporter,
                responsable_al_registrar=self.reporter,
                descripcion=f"Seguimiento {index}",
            )
            EvidenciaFotografica.objects.create(
                id=uuid.uuid4(),
                incidencia=incident,
                seguimiento=followup,
                archivo=f"quality/test-{index}.jpg",
                nombre_original=f"test-{index}.jpg",
                tipo_mime="image/jpeg",
                formato_origen=FormatoOrigenEvidencia.JPEG,
                tamano_bytes=100,
                cargada_por=self.reporter,
            )
        populated_count = self._detail_query_count(incident)
        # Django puede omitir consultas de prefetch cuando todas las relaciones
        # están vacías. El presupuesto poblado, no la diferencia contra cero,
        # es la protección estable frente a una consulta por cada fila.
        self.assertLess(empty_count, populated_count)
        self.assertLessEqual(populated_count, 8)
