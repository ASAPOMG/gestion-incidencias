from django.urls import path

from .views import (
    CategoriaCreateView,
    CategoriaListView,
    CategoriaUpdateView,
    UbicacionCreateView,
    UbicacionListView,
    UbicacionUpdateView,
)

app_name = "catalogs"

urlpatterns = [
    path("categorias/", CategoriaListView.as_view(), name="categoria-list"),
    path("categorias/crear/", CategoriaCreateView.as_view(), name="categoria-create"),
    path("categorias/<int:pk>/editar/", CategoriaUpdateView.as_view(), name="categoria-update"),
    path("ubicaciones/", UbicacionListView.as_view(), name="ubicacion-list"),
    path("ubicaciones/crear/", UbicacionCreateView.as_view(), name="ubicacion-create"),
    path("ubicaciones/<int:pk>/editar/", UbicacionUpdateView.as_view(), name="ubicacion-update"),
]
