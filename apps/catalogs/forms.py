from django import forms
from django.core.exceptions import ValidationError

from .models import Categoria, Ubicacion


class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ("nombre", "descripcion", "activa")
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}


class UbicacionForm(forms.ModelForm):
    class Meta:
        model = Ubicacion
        fields = ("nombre", "descripcion", "padre", "activa")
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = Ubicacion.objects.select_related("padre").order_by("nombre")
        if self.instance.pk:
            queryset = queryset.exclude(pk=self.instance.pk)
        self.fields["padre"].queryset = queryset
        self.fields["padre"].label_from_instance = lambda obj: obj.ruta

    def clean_activa(self):
        activa = self.cleaned_data["activa"]
        if self.instance.pk and self.instance.activa and not activa:
            if self.instance.hijas.filter(activa=True).exists():
                raise ValidationError("Desactive primero las ubicaciones dependientes activas.")
        return activa
