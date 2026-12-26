from datetime import datetime, time, timedelta

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.utils import timezone

from apps.catalogs.models import Ubicacion

from .models import ACTIVE_INCIDENT_STATES, EstadoIncidencia


def _period_bounds(start_date, end_date):
    current_tz = timezone.get_current_timezone()
    start = (
        timezone.make_aware(datetime.combine(start_date, time.min), current_tz)
        if start_date
        else None
    )
    end = (
        timezone.make_aware(
            datetime.combine(end_date + timedelta(days=1), time.min),
            current_tz,
        )
        if end_date
        else None
    )
    return start, end


def apply_dashboard_period(queryset, *, start_date=None, end_date=None):
    start, end = _period_bounds(start_date, end_date)
    if start is not None:
        queryset = queryset.filter(reportada_en__gte=start)
    if end is not None:
        queryset = queryset.filter(reportada_en__lt=end)
    return queryset


def _average_duration(queryset, *, start_field, end_field, extra_filter=None):
    population = queryset.filter(
        **{
            f"{start_field}__isnull": False,
            f"{end_field}__isnull": False,
        }
    )
    if extra_filter:
        population = population.filter(extra_filter)
    duration = ExpressionWrapper(
        F(end_field) - F(start_field),
        output_field=DurationField(),
    )
    result = population.aggregate(average=Avg(duration), population=Count("pk"))
    average = result["average"]
    return {
        "average_hours": (
            round(average.total_seconds() / 3600, 1)
            if average is not None
            else None
        ),
        "population": result["population"],
    }


def _location_routes(rows):
    locations = {
        item["id"]: item
        for item in Ubicacion.objects.values("id", "nombre", "padre_id")
    }

    def route(location_id):
        parts = []
        visited = set()
        current = locations.get(location_id)
        while current and current["id"] not in visited:
            visited.add(current["id"])
            parts.append(current["nombre"])
            current = locations.get(current["padre_id"])
        return " / ".join(reversed(parts))

    result = [
        {"id": row["ubicacion_id"], "label": route(row["ubicacion_id"]), "total": row["total"]}
        for row in rows
    ]
    return sorted(result, key=lambda item: (-item["total"], item["label"].casefold()))


def build_dashboard(queryset, *, start_date=None, end_date=None):
    base = apply_dashboard_period(
        queryset,
        start_date=start_date,
        end_date=end_date,
    ).order_by()
    counts = base.aggregate(
        total=Count("pk"),
        active=Count("pk", filter=Q(estado__in=ACTIVE_INCIDENT_STATES)),
        unassigned=Count(
            "pk",
            filter=Q(estado=EstadoIncidencia.REPORTADA, responsable__isnull=True),
        ),
        assigned=Count("pk", filter=Q(estado=EstadoIncidencia.ASIGNADA)),
        in_attention=Count("pk", filter=Q(estado=EstadoIncidencia.EN_ATENCION)),
        resolved=Count("pk", filter=Q(estado=EstadoIncidencia.RESUELTA)),
        closed=Count("pk", filter=Q(estado=EstadoIncidencia.CERRADA)),
        cancelled=Count("pk", filter=Q(estado=EstadoIncidencia.CANCELADA)),
    )

    state_counts = {
        row["estado"]: row["total"]
        for row in base.values("estado").annotate(total=Count("pk"))
    }
    states = [
        {"code": code, "label": label, "total": state_counts.get(code, 0)}
        for code, label in EstadoIncidencia.choices
    ]
    categories = list(
        base.values(
            "categoria_id",
            "categoria__nombre",
            "categoria__activa",
        )
        .annotate(total=Count("pk"))
        .order_by("-total", "categoria__nombre")
    )
    locations = _location_routes(
        list(
            base.values("ubicacion_id")
            .annotate(total=Count("pk"))
            .order_by("-total", "ubicacion_id")
        )
    )

    temporal_metrics = [
        {
            "key": "assignment",
            "label": "Tiempo hasta primera asignación",
            "interpretation": "Promedio desde el reporte hasta la primera asignación.",
            "limitation": "Solo incluye incidencias con reportada_en y asignada_en.",
            **_average_duration(
                base,
                start_field="reportada_en",
                end_field="asignada_en",
            ),
        },
        {
            "key": "first_attention",
            "label": "Tiempo desde primera asignación hasta primera atención",
            "interpretation": "Promedio entre la primera asignación y el primer inicio histórico.",
            "limitation": (
                "No representa el inicio del Responsable actual después de una reasignación."
            ),
            **_average_duration(
                base,
                start_field="asignada_en",
                end_field="atencion_iniciada_en",
            ),
        },
        {
            "key": "resolution",
            "label": "Tiempo hasta resolución vigente",
            "interpretation": "Promedio desde la primera atención hasta la resolución vigente.",
            "limitation": (
                "Incluye devoluciones y reasignaciones; no evalúa al Responsable actual."
            ),
            **_average_duration(
                base,
                start_field="atencion_iniciada_en",
                end_field="resuelta_en",
                extra_filter=Q(
                    estado__in=(EstadoIncidencia.RESUELTA, EstadoIncidencia.CERRADA)
                ),
            ),
        },
        {
            "key": "closure",
            "label": "Tiempo total hasta cierre",
            "interpretation": "Promedio desde el reporte hasta el cierre administrativo.",
            "limitation": "Solo incluye incidencias cerradas con ambos hitos.",
            **_average_duration(
                base,
                start_field="reportada_en",
                end_field="cerrada_en",
                extra_filter=Q(estado=EstadoIncidencia.CERRADA),
            ),
        },
    ]
    chart_data = {
        "states": {
            "labels": [item["label"] for item in states],
            "values": [item["total"] for item in states],
        },
        "categories": {
            "labels": [item["categoria__nombre"] for item in categories],
            "values": [item["total"] for item in categories],
        },
        "locations": {
            "labels": [item["label"] for item in locations],
            "values": [item["total"] for item in locations],
        },
    }
    return {
        "counts": counts,
        "states": states,
        "categories": categories,
        "locations": locations,
        "temporal_metrics": temporal_metrics,
        "chart_data": chart_data,
    }
