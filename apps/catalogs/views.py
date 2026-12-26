from django.contrib import messages
from django.http import HttpResponseRedirect
from django.urls import reverse_lazy
from django.views.generic import CreateView, ListView, UpdateView

from apps.core.mixins import AuthenticatedPermissionRequiredMixin

from .forms import CategoriaForm, UbicacionForm
from .models import Categoria, Ubicacion
from .services import save_catalog_object


class CatalogFormMixin:
    def form_valid(self, form):
        self.object = save_catalog_object(form=form, actor=self.request.user)
        messages.success(self.request, self.success_message)
        return HttpResponseRedirect(self.get_success_url())


class CategoriaListView(AuthenticatedPermissionRequiredMixin, ListView):
    model = Categoria
    permission_required = "catalogs.manage_categoria"
    template_name = "catalogs/categoria_list.html"
    context_object_name = "categorias"


class CategoriaCreateView(CatalogFormMixin, AuthenticatedPermissionRequiredMixin, CreateView):
    model = Categoria
    form_class = CategoriaForm
    permission_required = "catalogs.manage_categoria"
    template_name = "catalogs/categoria_form.html"
    success_url = reverse_lazy("catalogs:categoria-list")
    success_message = "La categoría fue creada correctamente."


class CategoriaUpdateView(CatalogFormMixin, AuthenticatedPermissionRequiredMixin, UpdateView):
    model = Categoria
    form_class = CategoriaForm
    permission_required = "catalogs.manage_categoria"
    template_name = "catalogs/categoria_form.html"
    success_url = reverse_lazy("catalogs:categoria-list")
    success_message = "La categoría fue actualizada correctamente."


class UbicacionListView(AuthenticatedPermissionRequiredMixin, ListView):
    model = Ubicacion
    permission_required = "catalogs.manage_ubicacion"
    template_name = "catalogs/ubicacion_list.html"
    context_object_name = "ubicaciones"

    def get_queryset(self):
        return super().get_queryset().select_related("padre")


class UbicacionCreateView(CatalogFormMixin, AuthenticatedPermissionRequiredMixin, CreateView):
    model = Ubicacion
    form_class = UbicacionForm
    permission_required = "catalogs.manage_ubicacion"
    template_name = "catalogs/ubicacion_form.html"
    success_url = reverse_lazy("catalogs:ubicacion-list")
    success_message = "La ubicación fue creada correctamente."


class UbicacionUpdateView(CatalogFormMixin, AuthenticatedPermissionRequiredMixin, UpdateView):
    model = Ubicacion
    form_class = UbicacionForm
    permission_required = "catalogs.manage_ubicacion"
    template_name = "catalogs/ubicacion_form.html"
    success_url = reverse_lazy("catalogs:ubicacion-list")
    success_message = "La ubicación fue actualizada correctamente."
