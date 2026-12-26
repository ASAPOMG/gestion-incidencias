from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.audit.models import AuditAction, AuditEvent

from .models import Usuario
from .roles import (
    BUSINESS_ROLES,
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)


class RoleBootstrapTests(TestCase):
    def test_bootstrap_is_idempotent(self):
        call_command("bootstrap_roles")
        call_command("bootstrap_roles")

        self.assertEqual(Group.objects.filter(name__in=BUSINESS_ROLES).count(), 4)
        self.assertTrue(Group.objects.filter(name=ROLE_REPORTANTE).exists())
        self.assertFalse(Group.objects.filter(name="Capturista").exists())
        reporter = Group.objects.get(name=ROLE_REPORTANTE)
        self.assertTrue(reporter.permissions.filter(codename="add_incidencia").exists())
        self.assertTrue(reporter.permissions.filter(codename="add_evidenciafotografica").exists())
        admin = Group.objects.get(name=ROLE_ADMINISTRADOR)
        self.assertTrue(admin.permissions.filter(codename="view_usuario").exists())
        self.assertTrue(admin.permissions.filter(codename="view_auditevent").exists())
        self.assertFalse(admin.permissions.filter(codename="add_evidenciafotografica").exists())
        self.assertFalse(admin.permissions.filter(codename="assign_incidencia").exists())
        direction = Group.objects.get(name=ROLE_DIRECCION)
        self.assertTrue(direction.permissions.filter(codename="assign_incidencia").exists())
        self.assertTrue(direction.permissions.filter(codename="reassign_incidencia").exists())
        self.assertTrue(direction.permissions.filter(codename="close_incidencia").exists())
        self.assertTrue(direction.permissions.filter(codename="cancel_incidencia").exists())
        self.assertTrue(direction.permissions.filter(codename="reclassify_incidencia").exists())
        self.assertFalse(admin.permissions.filter(codename="reclassify_incidencia").exists())
        responsible = Group.objects.get(name=ROLE_RESPONSABLE)
        self.assertTrue(
            responsible.permissions.filter(codename="start_attention_incidencia").exists()
        )
        self.assertTrue(responsible.permissions.filter(codename="resolve_incidencia").exists())
        self.assertFalse(responsible.permissions.filter(codename="close_incidencia").exists())


class AuthenticationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.user = Usuario.objects.create_user(username="responsable", password="Clave-Segura-2026")
        cls.user.groups.add(Group.objects.get(name=ROLE_REPORTANTE))

    def test_active_user_can_login_and_login_is_audited(self):
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "responsable", "password": "Clave-Segura-2026"},
        )

        self.assertRedirects(response, reverse("core:home"))
        event = AuditEvent.objects.filter(action=AuditAction.LOGIN_SUCCESS, actor=self.user).latest("created_at")
        self.assertEqual(event.target_id, str(self.user.pk))

    def test_inactive_user_cannot_login(self):
        self.user.is_active = False
        self.user.save()

        response = self.client.post(
            reverse("accounts:login"),
            {"username": "responsable", "password": "Clave-Segura-2026"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_post_and_is_audited(self):
        self.client.force_login(self.user)

        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        response = self.client.post(reverse("accounts:logout"))

        self.assertRedirects(response, reverse("accounts:login"))
        self.assertTrue(AuditEvent.objects.filter(action=AuditAction.LOGOUT, actor=self.user).exists())

    def test_there_is_no_public_registration_route(self):
        self.assertEqual(self.client.get("/cuentas/registro/").status_code, 404)


class AccountPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.admin_user = Usuario.objects.create_user(username="admin-negocio", password="Clave-Segura-2026")
        cls.admin_user.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.reporter = Usuario.objects.create_user(username="reportante", password="Clave-Segura-2026")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("accounts:list"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)

    def test_reporter_is_forbidden_from_account_management(self):
        self.client.force_login(self.reporter)

        self.assertEqual(self.client.get(reverse("accounts:list")).status_code, 403)

    def test_business_administrator_can_view_accounts(self):
        self.client.force_login(self.admin_user)

        response = self.client.get(reverse("accounts:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.reporter.username)

    def test_business_administrator_can_create_account_and_action_is_audited(self):
        self.client.force_login(self.admin_user)
        reporter_group = Group.objects.get(name=ROLE_REPORTANTE)

        response = self.client.post(
            reverse("accounts:create"),
            {
                "username": "nuevo-reportante",
                "first_name": "Usuario",
                "last_name": "Prueba",
                "email": "",
                "is_active": "on",
                "groups": [reporter_group.pk],
                "password1": "Clave-Segura-2026",
                "password2": "Clave-Segura-2026",
            },
        )

        self.assertRedirects(response, reverse("accounts:list"))
        created = Usuario.objects.get(username="nuevo-reportante")
        self.assertTrue(created.check_password("Clave-Segura-2026"))
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditAction.USER_CREATED,
                actor=self.admin_user,
                target_id=str(created.pk),
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditAction.USER_ROLES_CHANGED,
                actor=self.admin_user,
                target_id=str(created.pk),
            ).exists()
        )
