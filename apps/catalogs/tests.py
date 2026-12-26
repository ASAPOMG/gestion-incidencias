from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    synchronize_roles_and_permissions,
)
from apps.audit.models import AuditAction, AuditEvent

from .forms import UbicacionForm
from .models import Categoria, Ubicacion


class CatalogModelTests(TestCase):
    def test_initial_categories_are_loaded_and_locations_are_empty(self):
        self.assertEqual(Categoria.objects.count(), 9)
        self.assertTrue(Categoria.objects.filter(nombre="Equipamiento de cómputo").exists())
        self.assertEqual(Ubicacion.objects.count(), 0)

    def test_category_name_is_case_insensitive_unique(self):
        Categoria.objects.create(nombre="Categoría sintética")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Categoria.objects.create(nombre="categoría SINTÉTICA")

    def test_location_path_and_cycle_validation(self):
        root = Ubicacion.objects.create(nombre="Edificio sintético")
        child = Ubicacion.objects.create(nombre="Aula sintética", padre=root)
        self.assertEqual(child.ruta, "Edificio sintético / Aula sintética")

        root.padre = child
        with self.assertRaises(ValidationError):
            root.full_clean()

    def test_active_parent_cannot_be_deactivated_before_active_child(self):
        root = Ubicacion.objects.create(nombre="Raíz sintética")
        Ubicacion.objects.create(nombre="Hija sintética", padre=root)
        form = UbicacionForm(
            {"nombre": root.nombre, "descripcion": "", "padre": "", "activa": ""},
            instance=root,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Desactive primero", form.errors["activa"][0])


class CatalogPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="catalog-reporter", password="Clave-Segura-2026")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="catalog-direction", password="Clave-Segura-2026")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.admin = Usuario.objects.create_user(username="catalog-admin", password="Clave-Segura-2026")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))

    def test_reporter_cannot_manage_catalogs(self):
        self.client.force_login(self.reporter)
        self.assertEqual(self.client.get(reverse("catalogs:categoria-list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("catalogs:ubicacion-list")).status_code, 403)

    def test_direction_can_create_location_and_action_is_audited(self):
        self.client.force_login(self.direction)
        response = self.client.post(
            reverse("catalogs:ubicacion-create"),
            {"nombre": "Ubicación sintética", "descripcion": "Solo prueba", "activa": "on"},
        )
        self.assertRedirects(response, reverse("catalogs:ubicacion-list"))
        location = Ubicacion.objects.get(nombre="Ubicación sintética")
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditAction.LOCATION_CREATED,
                actor=self.direction,
                target_id=str(location.pk),
            ).exists()
        )

    def test_administrator_can_manage_catalogs(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("catalogs:categoria-list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalogs:ubicacion-list")).status_code, 200)
