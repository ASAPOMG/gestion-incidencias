from django.db import connection
from django.test import TestCase
from django.urls import reverse


class HealthCheckTests(TestCase):
    def test_health_check_uses_postgresql(self):
        response = self.client.get(reverse("core:health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "postgresql"})
        self.assertEqual(connection.vendor, "postgresql")


class FirstRunTests(TestCase):
    def test_setup_hint_follows_permissions_and_active_locations(self):
        from apps.accounts.models import Usuario
        from apps.catalogs.models import Ubicacion

        user = Usuario.objects.create_user("sin-rol")
        self.client.force_login(user)
        url = reverse("catalogs:ubicacion-create")
        self.assertNotContains(self.client.get("/"), url)
        admin = Usuario.objects.create_superuser("operaciones")
        self.client.force_login(admin)
        self.assertContains(self.client.get("/"), url)
        Ubicacion.objects.create(nombre="Área de pruebas")
        self.assertNotContains(self.client.get("/"), url)

    def test_private_demo_routes_are_absent(self):
        for url in ("/demo-empresa/", "/demo-calidad-iso/"):
            self.assertEqual(self.client.get(url).status_code, 404)
