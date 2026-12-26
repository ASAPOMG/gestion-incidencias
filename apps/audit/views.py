from django.views.generic import ListView

from apps.core.mixins import AuthenticatedPermissionRequiredMixin

from .models import AuditEvent


class AuditEventListView(AuthenticatedPermissionRequiredMixin, ListView):
    model = AuditEvent
    permission_required = "audit.view_auditevent"
    template_name = "audit/event_list.html"
    context_object_name = "events"
    paginate_by = 50

    def get_queryset(self):
        return super().get_queryset().select_related("actor")
