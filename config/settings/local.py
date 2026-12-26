"""Desarrollo local. Las claves y la conexión siempre se reciben por entorno."""
from .base import *  # noqa: F403

DEBUG = True
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
