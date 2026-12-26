from django.db import transaction

from .models import AuditEvent


SENSITIVE_KEYS = {"password", "password1", "password2", "secret", "token", "authorization"}


def sanitize_metadata(value):
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if str(key).lower() in SENSITIVE_KEYS else sanitize_metadata(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_metadata(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


@transaction.atomic
def record_event(*, action, summary, actor=None, target=None, metadata=None):
    return AuditEvent.objects.create(
        action=action,
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        target_type=target._meta.label_lower if target is not None else "",
        target_id=str(target.pk) if target is not None and target.pk is not None else "",
        summary=summary,
        metadata=sanitize_metadata(metadata or {}),
    )
