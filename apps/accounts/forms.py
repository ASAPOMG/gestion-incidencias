from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import Group

from .models import Usuario
from .roles import BUSINESS_ROLES


class BusinessRolesMixin:
    def configure_roles(self):
        self.fields["groups"].queryset = Group.objects.filter(name__in=BUSINESS_ROLES).order_by("name")
        self.fields["groups"].required = True
        self.fields["groups"].label = "Roles"
        self.fields["groups"].help_text = "Seleccione uno o más roles institucionales autorizados."


class UsuarioCreationForm(BusinessRolesMixin, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Usuario
        fields = (
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "groups",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.configure_roles()


class UsuarioUpdateForm(BusinessRolesMixin, forms.ModelForm):
    class Meta:
        model = Usuario
        fields = (
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "groups",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.configure_roles()
