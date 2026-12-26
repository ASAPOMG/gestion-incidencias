from django.urls import path

from .pdf_reports import dashboard_pdf_report, incident_pdf_report
from .views import (
    DashboardView,
    EvidenciaCreateView,
    EvidenciaView,
    IncidenciaCreateView,
    IncidenciaDetailView,
    IncidenciaListView,
    IncidenciaAssignView,
    IncidenciaCancelView,
    IncidenciaClassificationReviewView,
    IncidenciaCloseView,
    IncidenciaReassignView,
    IncidenciaResolveView,
    IncidenciaReturnAttentionView,
    IncidenciaStartAttentionView,
    SeguimientoCreateView,
)

app_name = "incidents"

urlpatterns = [
    path("", IncidenciaListView.as_view(), name="list"),
    path("dashboard/", DashboardView.as_view(), name="dashboard"),
    path("dashboard/informe.pdf", dashboard_pdf_report, name="dashboard-pdf"),
    path("registrar/", IncidenciaCreateView.as_view(), name="create"),
    path("<str:folio>/informe.pdf", incident_pdf_report, name="detail-pdf"),
    path("<str:folio>/", IncidenciaDetailView.as_view(), name="detail"),
    path("<str:folio>/evidencias/agregar/", EvidenciaCreateView.as_view(), name="evidence-create"),
    path("<str:folio>/evidencias/<uuid:pk>/", EvidenciaView.as_view(), name="evidence"),
    path("<str:folio>/asignar/", IncidenciaAssignView.as_view(), name="assign"),
    path("<str:folio>/reasignar/", IncidenciaReassignView.as_view(), name="reassign"),
    path(
        "<str:folio>/revisar-clasificacion/",
        IncidenciaClassificationReviewView.as_view(),
        name="reclassify",
    ),
    path(
        "<str:folio>/iniciar-atencion/",
        IncidenciaStartAttentionView.as_view(),
        name="start-attention",
    ),
    path("<str:folio>/resolver/", IncidenciaResolveView.as_view(), name="resolve"),
    path("<str:folio>/cerrar/", IncidenciaCloseView.as_view(), name="close"),
    path("<str:folio>/cancelar/", IncidenciaCancelView.as_view(), name="cancel"),
    path(
        "<str:folio>/devolver-atencion/",
        IncidenciaReturnAttentionView.as_view(),
        name="return-attention",
    ),
    path(
        "<str:folio>/seguimientos/agregar/",
        SeguimientoCreateView.as_view(),
        name="followup-create",
    ),
]
