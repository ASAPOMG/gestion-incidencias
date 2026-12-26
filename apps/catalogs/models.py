from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower


class Categoria(models.Model):
    nombre = models.CharField("nombre", max_length=100)
    descripcion = models.TextField("descripción", blank=True)
    activa = models.BooleanField("activa", default=True)
    creada_en = models.DateTimeField("creada en", auto_now_add=True)
    actualizada_en = models.DateTimeField("actualizada en", auto_now=True)

    class Meta:
        verbose_name = "categoría"
        verbose_name_plural = "categorías"
        ordering = ("nombre",)
        constraints = [
            models.UniqueConstraint(Lower("nombre"), name="catalogs_categoria_nombre_ci_unique"),
        ]
        permissions = [("manage_categoria", "Puede administrar categorías")]

    def __str__(self):
        return self.nombre


class Ubicacion(models.Model):
    nombre = models.CharField("nombre", max_length=120)
    descripcion = models.TextField("descripción", blank=True)
    padre = models.ForeignKey(
        "self",
        verbose_name="ubicación superior",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="hijas",
    )
    activa = models.BooleanField("activa", default=True)
    creada_en = models.DateTimeField("creada en", auto_now_add=True)
    actualizada_en = models.DateTimeField("actualizada en", auto_now=True)

    class Meta:
        verbose_name = "ubicación"
        verbose_name_plural = "ubicaciones"
        ordering = ("nombre",)
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"),
                "padre",
                name="catalogs_ubicacion_nombre_padre_ci_unique",
                nulls_distinct=False,
            ),
        ]
        permissions = [("manage_ubicacion", "Puede administrar ubicaciones")]

    def clean(self):
        super().clean()
        if self.pk and self.padre_id == self.pk:
            raise ValidationError({"padre": "Una ubicación no puede depender de sí misma."})

        ancestor = self.padre
        visited = set()
        while ancestor is not None:
            if ancestor.pk in visited or (self.pk and ancestor.pk == self.pk):
                raise ValidationError({"padre": "La jerarquía de ubicaciones no puede contener ciclos."})
            if ancestor.pk:
                visited.add(ancestor.pk)
            ancestor = ancestor.padre

    @property
    def ruta(self):
        parts = [self.nombre]
        ancestor = self.padre
        visited = {self.pk} if self.pk else set()
        while ancestor is not None and ancestor.pk not in visited:
            parts.append(ancestor.nombre)
            if ancestor.pk:
                visited.add(ancestor.pk)
            ancestor = ancestor.padre
        return " / ".join(reversed(parts))

    def __str__(self):
        return self.ruta
