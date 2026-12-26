from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Usuario
from apps.accounts.roles import ROLE_ADMINISTRADOR, ROLE_REPORTANTE, synchronize_roles_and_permissions

from .models import AuditAction, AuditEvent
from .services import record_event


class AuditEventTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.user = Usuario.objects.create_user(username="usuario-auditado", password="Clave-Segura-2026")

    def test_event_is_append_only(self):
        event = record_event(action=AuditAction.LOGIN_SUCCESS, actor=self.user, summary="Evento de prueba")
        event.summary = "Intento de cambio"

        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            event.delete()
        with self.assertRaises(ValidationError):
            AuditEvent.objects.filter(pk=event.pk).update(summary="Cambio masivo")
        with self.assertRaises(ValidationError):
            AuditEvent.objects.filter(pk=event.pk).delete()

    def test_sensitive_metadata_is_redacted(self):
        event = record_event(
            action=AuditAction.USER_UPDATED,
            actor=self.user,
            target=self.user,
            summary="Prueba de redacción",
            metadata={"password": "no-guardar", "nested": {"token": "secreto"}, "field": "email"},
        )

        self.assertEqual(event.metadata["password"], "[REDACTED]")
        self.assertEqual(event.metadata["nested"]["token"], "[REDACTED]")
        self.assertEqual(event.metadata["field"], "email")

    def test_role_changes_are_audited_without_passwords(self):
        self.user.groups.add(Group.objects.get(name=ROLE_REPORTANTE))

        event = AuditEvent.objects.filter(
            action=AuditAction.USER_ROLES_CHANGED,
            target_id=str(self.user.pk),
        ).latest("created_at")
        self.assertEqual(event.metadata["roles"], [ROLE_REPORTANTE])
        self.assertNotIn("password", str(event.metadata).lower())


class AuditPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.admin_user = Usuario.objects.create_user(username="admin-audit", password="Clave-Segura-2026")
        cls.admin_user.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.reporter = Usuario.objects.create_user(username="reporter-audit", password="Clave-Segura-2026")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))

    def test_administrator_can_view_audit_events(self):
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse("audit:list"))
        self.assertEqual(response.status_code, 200)

    def test_reporter_cannot_view_audit_events(self):
        self.client.force_login(self.reporter)
        response = self.client.get(reverse("audit:list"))
        self.assertEqual(response.status_code, 403)
