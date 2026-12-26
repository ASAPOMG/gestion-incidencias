from django.contrib import admin

from .models import (
    EvidenciaFotografica,
    FolioConsecutivo,
    HistorialIncidencia,
    Incidencia,
    SeguimientoIncidencia,
)


class ReadOnlyDomainAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Incidencia)
class IncidenciaAdmin(ReadOnlyDomainAdmin):
    list_display = (
        "folio",
        "titulo",
        "estado",
        "responsable",
        "prioridad",
        "categoria",
        "ubicacion",
        "reportada_en",
    )
    list_filter = ("estado", "prioridad", "categoria")
    search_fields = (
        "folio",
        "titulo",
        "descripcion",
        "registrado_por__username",
        "reportante_nombre",
    )


@admin.register(EvidenciaFotografica)
class EvidenciaFotograficaAdmin(ReadOnlyDomainAdmin):
    list_display = (
        "id",
        "incidencia",
        "formato_origen",
        "tipo_mime",
        "tamano_bytes",
        "cargada_por",
        "creada_en",
    )


@admin.register(HistorialIncidencia)
class HistorialIncidenciaAdmin(ReadOnlyDomainAdmin):
    list_display = ("incidencia", "tipo_evento", "actor", "creado_en")
    list_filter = ("tipo_evento", "creado_en")


@admin.register(FolioConsecutivo)
class FolioConsecutivoAdmin(ReadOnlyDomainAdmin):
    list_display = ("anio", "ultimo_numero", "actualizado_en")


@admin.register(SeguimientoIncidencia)
class SeguimientoIncidenciaAdmin(ReadOnlyDomainAdmin):
    list_display = (
        "id",
        "incidencia",
        "autor",
        "responsable_al_registrar",
        "creado_en",
    )
    search_fields = ("incidencia__folio", "autor__username", "descripcion")
