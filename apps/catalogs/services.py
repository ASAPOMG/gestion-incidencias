from django.db import transaction

from apps.audit.models import AuditAction
from apps.audit.services import record_event


@transaction.atomic
def save_catalog_object(*, form, actor):
    created = form.instance.pk is None
    instance = form.save()
    is_category = instance._meta.model_name == "categoria"
    action = (
        AuditAction.CATEGORY_CREATED
        if is_category and created
        else AuditAction.CATEGORY_UPDATED
        if is_category
        else AuditAction.LOCATION_CREATED
        if created
        else AuditAction.LOCATION_UPDATED
    )
    label = "Categoría" if is_category else "Ubicación"
    record_event(
        action=action,
        actor=actor,
        target=instance,
        summary=f"{label} {'creada' if created else 'actualizada'}: {instance.nombre}",
        metadata={"activa": instance.activa},
    )
    return instance
