from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from .models import AuditAction
from .services import record_event


@receiver(user_logged_in)
def audit_login(sender, request, user, **kwargs):
    record_event(
        action=AuditAction.LOGIN_SUCCESS,
        actor=user,
        target=user,
        summary=f"Inicio de sesión: {user.username}",
    )


@receiver(user_logged_out)
def audit_logout(sender, request, user, **kwargs):
    if user is None:
        return
    record_event(
        action=AuditAction.LOGOUT,
        actor=user,
        target=user,
        summary=f"Cierre de sesión: {user.username}",
    )
