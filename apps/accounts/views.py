from django.contrib import messages
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import reverse_lazy
from django.views.generic import CreateView, ListView, UpdateView

from apps.core.mixins import AuthenticatedPermissionRequiredMixin

from .forms import UsuarioCreationForm, UsuarioUpdateForm
from .models import Usuario


class SessionLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True


class SessionLogoutView(LogoutView):
    http_method_names = ["post"]


class UsuarioListView(AuthenticatedPermissionRequiredMixin, ListView):
    model = Usuario
    permission_required = "accounts.view_usuario"
    template_name = "accounts/usuario_list.html"
    context_object_name = "usuarios"
    paginate_by = 25

    def get_queryset(self):
        return super().get_queryset().prefetch_related("groups")


class UsuarioCreateView(AuthenticatedPermissionRequiredMixin, CreateView):
    model = Usuario
    form_class = UsuarioCreationForm
    permission_required = "accounts.add_usuario"
    template_name = "accounts/usuario_form.html"
    success_url = reverse_lazy("accounts:list")

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "La cuenta fue creada correctamente.")
        return response


class UsuarioUpdateView(AuthenticatedPermissionRequiredMixin, UpdateView):
    model = Usuario
    form_class = UsuarioUpdateForm
    permission_required = "accounts.change_usuario"
    template_name = "accounts/usuario_form.html"
    success_url = reverse_lazy("accounts:list")

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "La cuenta fue actualizada correctamente.")
        return response
