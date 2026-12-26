from django.contrib import admin
from django.urls import include, path


urlpatterns = [
    path("admin/", admin.site.urls),
    path("cuentas/", include("apps.accounts.urls")),
    path("auditoria/", include("apps.audit.urls")),
    path("catalogos/", include("apps.catalogs.urls")),
    path("incidencias/", include("apps.incidents.urls")),
    path("", include("apps.core.urls")),
]
