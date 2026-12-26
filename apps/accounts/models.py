from django.contrib.auth.models import AbstractUser
from django.db import models


class Usuario(AbstractUser):
    updated_at = models.DateTimeField("última actualización", auto_now=True)

    class Meta:
        verbose_name = "usuario"
        verbose_name_plural = "usuarios"
        ordering = ("username",)

    def __str__(self):
        return self.get_full_name() or self.username
