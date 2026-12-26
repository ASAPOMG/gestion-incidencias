from django.contrib.auth.models import Group, Permission


ROLE_REPORTANTE = "Reportante"
ROLE_RESPONSABLE = "Responsable"
ROLE_DIRECCION = "Dirección Administrativa"
ROLE_ADMINISTRADOR = "Administrador"

BUSINESS_ROLES = (
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    ROLE_DIRECCION,
    ROLE_ADMINISTRADOR,
)

INCIDENT_BASE_PERMISSION_KEYS = (
    ("incidents", "view_incidencia"),
    ("incidents", "view_evidenciafotografica"),
    ("incidents", "view_historialincidencia"),
    ("incidents", "view_seguimientoincidencia"),
)

ROLE_PERMISSION_KEYS = {
    ROLE_REPORTANTE: (
        *INCIDENT_BASE_PERMISSION_KEYS,
        ("incidents", "add_incidencia"),
        ("incidents", "add_evidenciafotografica"),
    ),
    ROLE_RESPONSABLE: (
        *INCIDENT_BASE_PERMISSION_KEYS,
        ("incidents", "add_incidencia"),
        ("incidents", "add_evidenciafotografica"),
        ("incidents", "view_assigned_incidencias"),
        ("incidents", "start_attention_incidencia"),
        ("incidents", "resolve_incidencia"),
        ("incidents", "add_seguimientoincidencia"),
    ),
    ROLE_DIRECCION: (
        *INCIDENT_BASE_PERMISSION_KEYS,
        ("incidents", "add_incidencia"),
        ("incidents", "add_evidenciafotografica"),
        ("incidents", "view_all_incidencias"),
        ("incidents", "assign_incidencia"),
        ("incidents", "reassign_incidencia"),
        ("incidents", "close_incidencia"),
        ("incidents", "cancel_incidencia"),
        ("incidents", "return_to_attention_incidencia"),
        ("incidents", "reclassify_incidencia"),
        ("catalogs", "manage_categoria"),
        ("catalogs", "manage_ubicacion"),
    ),
    ROLE_ADMINISTRADOR: (
        *INCIDENT_BASE_PERMISSION_KEYS,
        ("incidents", "view_all_incidencias"),
        ("catalogs", "manage_categoria"),
        ("catalogs", "manage_ubicacion"),
        ("accounts", "add_usuario"),
        ("accounts", "change_usuario"),
        ("accounts", "view_usuario"),
        ("audit", "view_auditevent"),
        ("auth", "view_group"),
    ),
}


def synchronize_roles_and_permissions():
    groups = {name: Group.objects.get_or_create(name=name)[0] for name in BUSINESS_ROLES}
    for role_name, permission_keys in ROLE_PERMISSION_KEYS.items():
        permissions = Permission.objects.none()
        for app_label, codename in permission_keys:
            permissions = permissions | Permission.objects.filter(
                content_type__app_label=app_label,
                codename=codename,
            )
        groups[role_name].permissions.set(permissions.distinct())
    return groups
