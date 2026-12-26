from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Usuario


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    readonly_fields = (*UserAdmin.readonly_fields, "updated_at")
    fieldsets = (*UserAdmin.fieldsets, ("Trazabilidad", {"fields": ("updated_at",)}))
