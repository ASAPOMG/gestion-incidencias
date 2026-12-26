from datetime import datetime, time

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .models import EvidenciaFotografica, Incidencia


def incidents_visible_to(user):
    queryset = Incidencia.objects.select_related(
        "registrado_por",
        "reportante_usuario",
        "responsable",
        "categoria",
        "ubicacion",
        "ubicacion__padre",
    ).annotate(
        tiene_evidencia=Exists(EvidenciaFotografica.objects.filter(incidencia_id=OuterRef("pk")))
    )
    if not user.is_authenticated:
        return queryset.none()
    if user.is_superuser or user.has_perm("incidents.view_all_incidencias"):
        return queryset

    scope = Q(registrado_por=user) | Q(reportante_usuario=user)
    if user.has_perm("incidents.view_assigned_incidencias"):
        scope |= Q(responsable=user)
    return queryset.filter(scope).distinct()


def apply_incident_filters(queryset, cleaned_data, *, include_reporter_name=False):
    query = cleaned_data.get("q")
    if query:
        search = Q(folio__icontains=query) | Q(titulo__icontains=query) | Q(descripcion__icontains=query)
        if include_reporter_name:
            search |= Q(reportante_nombre__icontains=query)
        queryset = queryset.filter(search)
    for field in (
        "estado",
        "prioridad",
        "categoria",
        "ubicacion",
        "registrado_por",
        "tipo_reportante",
        "canal_origen",
    ):
        value = cleaned_data.get(field)
        if value:
            queryset = queryset.filter(**{field: value})

    responsable = cleaned_data.get("responsable")
    if responsable == "sin_asignar":
        queryset = queryset.filter(responsable__isnull=True)
    elif responsable:
        queryset = queryset.filter(responsable_id=responsable)

    evidencia = cleaned_data.get("evidencia")
    if evidencia == "con":
        queryset = queryset.filter(tiene_evidencia=True)
    elif evidencia == "sin":
        queryset = queryset.filter(tiene_evidencia=False)

    current_tz = timezone.get_current_timezone()
    if cleaned_data.get("desde"):
        start = timezone.make_aware(datetime.combine(cleaned_data["desde"], time.min), current_tz)
        queryset = queryset.filter(reportada_en__gte=start)
    if cleaned_data.get("hasta"):
        end = timezone.make_aware(datetime.combine(cleaned_data["hasta"], time.max), current_tz)
        queryset = queryset.filter(reportada_en__lte=end)
    return queryset
