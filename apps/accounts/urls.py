from django.urls import path

from . import views


app_name = "accounts"

urlpatterns = [
    path("ingresar/", views.SessionLoginView.as_view(), name="login"),
    path("salir/", views.SessionLogoutView.as_view(), name="logout"),
    path("", views.UsuarioListView.as_view(), name="list"),
    path("crear/", views.UsuarioCreateView.as_view(), name="create"),
    path("<int:pk>/editar/", views.UsuarioUpdateView.as_view(), name="update"),
]
