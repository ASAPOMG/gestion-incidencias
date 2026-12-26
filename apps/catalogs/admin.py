from django.contrib import admin

from .models import Categoria, Ubicacion


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "activa", "actualizada_en")
    list_filter = ("activa",)
    search_fields = ("nombre", "descripcion")
    readonly_fields = ("creada_en", "actualizada_en")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Ubicacion)
class UbicacionAdmin(admin.ModelAdmin):
    list_display = ("nombre", "padre", "activa", "actualizada_en")
    list_filter = ("activa",)
    search_fields = ("nombre", "descripcion")
    readonly_fields = ("creada_en", "actualizada_en")

    def has_delete_permission(self, request, obj=None):
        return False
