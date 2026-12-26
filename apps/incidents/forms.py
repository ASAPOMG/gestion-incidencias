from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from apps.catalogs.models import Categoria, Ubicacion

from .models import (
    CanalOrigen,
    EstadoIncidencia,
    Incidencia,
    Prioridad,
    TipoPersonaReportante,
)
from .lifecycle import eligible_responsibles


PHOTO_ACCEPT = "image/jpeg,image/png,image/heic,image/heif,image/webp,.heic,.heif"
PHOTO_HELP = (
    "Formatos JPEG/JPG, PNG, HEIC/HEIF o WebP; máximo 5 MiB y 25 MP de entrada."
)


class MultiplePhotoInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultiplePhotoField(forms.FileField):
    def clean(self, data, initial=None):
        single_clean = super().clean
        if data in (None, ""):
            return []
        items = list(data) if isinstance(data, (list, tuple)) else [data]
        if len(items) > 3:
            raise forms.ValidationError(
                "Puede adjuntar como máximo 3 fotografías por seguimiento."
            )
        return [single_clean(item, initial) for item in items]


class IncidenciaCreateForm(forms.ModelForm):
    modalidad_reportante = forms.ChoiceField(
        label="¿Quién comunicó la incidencia?",
        choices=(("PROPIO", "Yo la detecté o comuniqué"), ("TERCERO", "Otra persona la comunicó")),
        initial="PROPIO",
    )
    tipo_reportante = forms.ChoiceField(
        label="Tipo de persona reportante",
        required=False,
        choices=(
            ("", "Seleccione una opción"),
            *(
                choice
                for choice in TipoPersonaReportante.choices
                if choice[0] != TipoPersonaReportante.USUARIO_AUTENTICADO
            ),
        ),
    )
    reportante_nombre = forms.CharField(
        label="Nombre de la persona reportante",
        max_length=120,
        required=False,
        help_text="Opcional. No capture matrícula, teléfono, correo ni otros datos de contacto.",
    )
    canal_origen = forms.ChoiceField(
        label="Canal de origen",
        required=False,
        choices=(
            ("", "Seleccione una opción"),
            *(choice for choice in CanalOrigen.choices if choice[0] != CanalOrigen.SISTEMA),
        ),
    )
    fotografia = forms.FileField(
        label="Fotografía inicial",
        required=False,
        help_text=(
            f"Opcional al registrar. {PHOTO_HELP} Puede agregarse después."
        ),
        widget=forms.ClearableFileInput(attrs={"accept": PHOTO_ACCEPT}),
    )

    class Meta:
        model = Incidencia
        fields = ("titulo", "descripcion", "categoria", "ubicacion", "prioridad")
        labels = {"prioridad": "Prioridad propuesta"}
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(activa=True).order_by("nombre")
        locations = Ubicacion.objects.filter(activa=True).select_related("padre").order_by("nombre")
        self.fields["ubicacion"].queryset = locations
        self.fields["ubicacion"].label_from_instance = lambda obj: obj.ruta
        self.order_fields(
            (
                "titulo",
                "descripcion",
                "categoria",
                "ubicacion",
                "prioridad",
                "modalidad_reportante",
                "tipo_reportante",
                "reportante_nombre",
                "canal_origen",
                "fotografia",
            )
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("modalidad_reportante") == "TERCERO":
            if not cleaned.get("tipo_reportante"):
                self.add_error("tipo_reportante", "Seleccione el tipo de persona reportante.")
            if not cleaned.get("canal_origen"):
                self.add_error("canal_origen", "Seleccione el canal de origen.")
        else:
            cleaned["tipo_reportante"] = ""
            cleaned["reportante_nombre"] = ""
            cleaned["canal_origen"] = ""
        return cleaned


class EvidenciaCreateForm(forms.Form):
    fotografia = forms.FileField(
        label="Fotografía",
        help_text=PHOTO_HELP,
        widget=forms.ClearableFileInput(attrs={"accept": PHOTO_ACCEPT}),
    )


class IncidenciaFilterForm(forms.Form):
    q = forms.CharField(label="Buscar", required=False, max_length=200)
    estado = forms.ChoiceField(label="Estado", required=False, choices=(("", "Todos"), *EstadoIncidencia.choices))
    prioridad = forms.ChoiceField(
        label="Prioridad", required=False, choices=(("", "Todas"), *Prioridad.choices)
    )
    categoria = forms.ModelChoiceField(
        label="Categoría", required=False, queryset=Categoria.objects.none(), empty_label="Todas"
    )
    ubicacion = forms.ModelChoiceField(
        label="Ubicación", required=False, queryset=Ubicacion.objects.none(), empty_label="Todas"
    )
    desde = forms.DateField(
        label="Desde", required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    hasta = forms.DateField(
        label="Hasta", required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    registrado_por = forms.ModelChoiceField(
        label="Registrado por",
        required=False,
        queryset=get_user_model().objects.none(),
        empty_label="Todos",
    )
    tipo_reportante = forms.ChoiceField(
        label="Persona reportante",
        required=False,
        choices=(("", "Todas"), *TipoPersonaReportante.choices),
    )
    canal_origen = forms.ChoiceField(
        label="Canal de origen", required=False, choices=(("", "Todos"), *CanalOrigen.choices)
    )
    evidencia = forms.ChoiceField(
        label="Evidencia fotográfica",
        required=False,
        choices=(("", "Todas"), ("con", "Con evidencia"), ("sin", "Sin evidencia")),
    )
    responsable = forms.ChoiceField(label="Responsable", required=False, choices=())

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.order_by("nombre")
        locations = Ubicacion.objects.select_related("padre").order_by("nombre")
        self.fields["ubicacion"].queryset = locations
        self.fields["ubicacion"].label_from_instance = lambda obj: obj.ruta

        privileged = user and (user.is_superuser or user.has_perm("incidents.view_all_incidencias"))
        if privileged:
            users = get_user_model().objects.order_by("username")
            self.fields["registrado_por"].queryset = users
            self.fields["responsable"].choices = [
                ("", "Todos"),
                ("sin_asignar", "Sin asignar"),
                *((str(item.pk), str(item)) for item in users),
            ]
        else:
            del self.fields["registrado_por"]
            del self.fields["responsable"]


class DashboardPeriodForm(forms.Form):
    desde = forms.DateField(
        label="Fecha inicial",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    hasta = forms.DateField(
        label="Fecha final",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("desde")
        end = cleaned.get("hasta")
        if start and end and start > end:
            raise forms.ValidationError(
                "La fecha inicial no puede ser posterior a la fecha final."
            )
        return cleaned


class LifecyclePreconditionForm(forms.Form):
    expected_state = forms.CharField(widget=forms.HiddenInput)
    expected_responsible_id = forms.CharField(required=False, widget=forms.HiddenInput)


class AssignmentForm(LifecyclePreconditionForm):
    responsable = forms.ModelChoiceField(
        label="Responsable",
        queryset=get_user_model().objects.none(),
        empty_label="Seleccione un Responsable",
        help_text="Solo se muestran cuentas activas autorizadas como Responsable.",
    )

    def __init__(self, *args, current_responsible=None, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = eligible_responsibles()
        if current_responsible is not None:
            queryset = queryset.exclude(pk=current_responsible.pk)
        self.fields["responsable"].queryset = queryset


class ReassignmentForm(AssignmentForm):
    motivo = forms.CharField(
        label="Motivo de la reasignación",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Explique brevemente por qué cambia el Responsable.",
    )


class ResolutionForm(LifecyclePreconditionForm):
    resumen_resolucion = forms.CharField(
        label="Resumen de la resolución",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Describa brevemente la atención realizada y su resultado.",
    )


class ReasonForm(LifecyclePreconditionForm):
    motivo = forms.CharField(
        label="Motivo",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 4}),
    )


class ConfirmationForm(LifecyclePreconditionForm):
    pass


class ClassificationReviewForm(LifecyclePreconditionForm):
    expected_category_id = forms.CharField(widget=forms.HiddenInput)
    expected_location_id = forms.CharField(widget=forms.HiddenInput)
    expected_priority = forms.CharField(widget=forms.HiddenInput)
    categoria = forms.ModelChoiceField(
        label="Categoría",
        queryset=Categoria.objects.none(),
        empty_label=None,
    )
    ubicacion = forms.ModelChoiceField(
        label="Ubicación",
        queryset=Ubicacion.objects.none(),
        empty_label=None,
    )
    prioridad = forms.ChoiceField(label="Prioridad", choices=Prioridad.choices)
    motivo = forms.CharField(
        label="Motivo de la revisión",
        max_length=500,
        strip=True,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=(
            "Explique por qué confirma o modifica la clasificación. "
            "No incluya datos personales innecesarios."
        ),
    )

    def __init__(self, *args, current_incident=None, **kwargs):
        super().__init__(*args, **kwargs)
        current_category_id = getattr(current_incident, "categoria_id", None)
        current_location_id = getattr(current_incident, "ubicacion_id", None)
        self.fields["categoria"].queryset = Categoria.objects.filter(
            Q(activa=True) | Q(pk=current_category_id)
        ).order_by("nombre")
        locations = Ubicacion.objects.filter(
            Q(activa=True) | Q(pk=current_location_id)
        ).select_related("padre").order_by("nombre")
        self.fields["ubicacion"].queryset = locations
        self.fields["ubicacion"].label_from_instance = lambda obj: obj.ruta


class SeguimientoCreateForm(LifecyclePreconditionForm):
    descripcion = forms.CharField(
        label="Descripción de las actividades realizadas",
        max_length=2000,
        strip=True,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text=(
            "Describa el avance de forma concreta. No incluya contraseñas, datos de contacto "
            "ni información personal innecesaria."
        ),
    )
    fotografias = MultiplePhotoField(
        label="Fotografías",
        required=False,
        help_text=(
            f"Opcional. Adjunte de 0 a 3 fotografías. {PHOTO_HELP} El límite aplica "
            "por archivo."
        ),
        widget=MultiplePhotoInput(
            attrs={
                "accept": PHOTO_ACCEPT,
                "multiple": True,
            }
        ),
    )
