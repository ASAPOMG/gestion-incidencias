from django.db.models.signals import m2m_changed, post_save, pre_save
from django.dispatch import receiver

from apps.audit.context import get_current_actor
from apps.audit.models import AuditAction
from apps.audit.services import record_event

from .models import Usuario


TRACKED_FIELDS = ("username", "first_name", "last_name", "email", "is_active", "is_staff")


@receiver(pre_save, sender=Usuario)
def capture_previous_user_state(sender, instance, **kwargs):
    if not instance.pk:
        instance._audit_previous = None
        return
    instance._audit_previous = sender.objects.filter(pk=instance.pk).values(*TRACKED_FIELDS).first()


@receiver(post_save, sender=Usuario)
def audit_user_save(sender, instance, created, **kwargs):
    actor = get_current_actor()
    if created:
        record_event(
            action=AuditAction.USER_CREATED,
            actor=actor,
            target=instance,
            summary=f"Cuenta creada: {instance.username}",
        )
        return

    previous = getattr(instance, "_audit_previous", None)
    if not previous:
        return
    changed = [field for field in TRACKED_FIELDS if previous.get(field) != getattr(instance, field)]
    if not changed:
        return
    if "is_active" in changed:
        action = AuditAction.USER_ACTIVATED if instance.is_active else AuditAction.USER_DEACTIVATED
    else:
        action = AuditAction.USER_UPDATED
    record_event(
        action=action,
        actor=actor,
        target=instance,
        summary=f"Cuenta actualizada: {instance.username}",
        metadata={"changed_fields": changed},
    )


@receiver(m2m_changed, sender=Usuario.groups.through)
def audit_user_roles(sender, instance, action, **kwargs):
    if action not in {"post_add", "post_remove", "post_clear"}:
        return
    record_event(
        action=AuditAction.USER_ROLES_CHANGED,
        actor=get_current_actor(),
        target=instance,
        summary=f"Roles actualizados: {instance.username}",
        metadata={"roles": list(instance.groups.order_by("name").values_list("name", flat=True))},
    )
