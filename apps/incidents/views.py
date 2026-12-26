from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, FormView, ListView, TemplateView

from apps.catalogs.models import Ubicacion
from apps.core.mixins import AuthenticatedPermissionRequiredMixin

from .forms import (
    AssignmentForm,
    ClassificationReviewForm,
    ConfirmationForm,
    DashboardPeriodForm,
    EvidenciaCreateForm,
    IncidenciaCreateForm,
    IncidenciaFilterForm,
    ReasonForm,
    ReassignmentForm,
    ResolutionForm,
    SeguimientoCreateForm,
)
from .dashboard import build_dashboard
from .followups import FollowupConflict, create_followup, user_can_add_followup
from .lifecycle import (
    LifecycleConflict,
    assign_incident,
    available_actions,
    cancel_incident,
    close_incident,
    reassign_incident,
    resolve_incident,
    return_to_attention,
    start_attention,
)
from .models import EvidenciaFotografica, Incidencia
from .reclassification import (
    ClassificationConflict,
    review_classification,
    user_can_reclassify,
)
from .selectors import apply_incident_filters, incidents_visible_to
from .services import add_evidence, create_incident


class IncidenciaListView(AuthenticatedPermissionRequiredMixin, ListView):
    model = Incidencia
    permission_required = "incidents.view_incidencia"
    template_name = "incidents/incidencia_list.html"
    context_object_name = "incidencias"
    paginate_by = 20
    page_kwarg = "pagina"

    def get_queryset(self):
        queryset = incidents_visible_to(self.request.user)
        self.filter_form = IncidenciaFilterForm(self.request.GET or None, user=self.request.user)
        if self.filter_form.is_valid():
            queryset = apply_incident_filters(
                queryset,
                self.filter_form.cleaned_data,
                include_reporter_name=(
                    self.request.user.is_superuser
                    or self.request.user.has_perm("incidents.view_all_incidencias")
                ),
            )
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_form"] = self.filter_form
        query = self.request.GET.copy()
        query.pop("pagina", None)
        context["querystring"] = query.urlencode()
        return context


class DashboardView(AuthenticatedPermissionRequiredMixin, TemplateView):
    permission_required = "incidents.view_all_incidencias"
    template_name = "incidents/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = DashboardPeriodForm(self.request.GET)
        context["period_form"] = form
        context["generated_at"] = timezone.now()
        if form.is_valid():
            start_date = form.cleaned_data.get("desde")
            end_date = form.cleaned_data.get("hasta")
            context["dashboard"] = build_dashboard(
                incidents_visible_to(self.request.user),
                start_date=start_date,
                end_date=end_date,
            )
            if start_date and end_date:
                context["period_label"] = (
                    f"Del {start_date:%d/%m/%Y} al {end_date:%d/%m/%Y}"
                )
            elif start_date:
                context["period_label"] = f"Desde el {start_date:%d/%m/%Y}"
            elif end_date:
                context["period_label"] = f"Hasta el {end_date:%d/%m/%Y}"
            else:
                context["period_label"] = "Todo el historial disponible"
        else:
            context["dashboard"] = None
            context["period_label"] = "Periodo inválido"
        return context


class IncidenciaCreateView(AuthenticatedPermissionRequiredMixin, FormView):
    form_class = IncidenciaCreateForm
    permission_required = "incidents.add_incidencia"
    template_name = "incidents/incidencia_form.html"

    def form_valid(self, form):
        try:
            self.object = create_incident(
                actor=self.request.user,
                title=form.cleaned_data["titulo"],
                description=form.cleaned_data["descripcion"],
                category=form.cleaned_data["categoria"],
                location=form.cleaned_data["ubicacion"],
                priority=form.cleaned_data["prioridad"],
                reporter_is_self=form.cleaned_data["modalidad_reportante"] == "PROPIO",
                reporter_type=form.cleaned_data.get("tipo_reportante"),
                reporter_name=form.cleaned_data.get("reportante_nombre", ""),
                source_channel=form.cleaned_data.get("canal_origen"),
                photo=form.cleaned_data["fotografia"],
            )
        except ValidationError as exc:
            if hasattr(exc, "message_dict"):
                for field, errors in exc.message_dict.items():
                    form.add_error(field if field in form.fields else None, errors)
            else:
                form.add_error(None, exc.messages)
            return self.form_invalid(form)
        messages.success(self.request, f"La incidencia {self.object.folio} fue registrada correctamente.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("incidents:detail", kwargs={"folio": self.object.folio})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["has_active_locations"] = Ubicacion.objects.filter(activa=True).exists()
        return context


class IncidenciaDetailView(AuthenticatedPermissionRequiredMixin, DetailView):
    model = Incidencia
    permission_required = "incidents.view_incidencia"
    template_name = "incidents/incidencia_detail.html"
    context_object_name = "incidencia"
    slug_field = "folio"
    slug_url_kwarg = "folio"

    def get_queryset(self):
        return incidents_visible_to(self.request.user).prefetch_related(
            "evidencias",
            "historial__actor",
            "seguimientos__autor",
            "seguimientos__responsable_al_registrar",
            "seguimientos__evidencias",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["can_add_evidence"] = self.request.user.has_perm(
            "incidents.add_evidenciafotografica"
        )
        context["lifecycle_actions"] = available_actions(self.request.user, self.object)
        context["has_lifecycle_actions"] = any(context["lifecycle_actions"].values())
        context["can_add_followup"] = user_can_add_followup(
            self.request.user,
            self.object,
        )
        context["can_reclassify"] = user_can_reclassify(
            self.request.user,
            self.object,
        )
        context["has_available_actions"] = (
            context["has_lifecycle_actions"]
            or context["can_add_followup"]
            or context["can_reclassify"]
        )
        all_evidences = list(self.object.evidencias.all())
        context["has_any_evidence"] = bool(all_evidences)
        context["evidencias_generales"] = [
            evidence
            for evidence in all_evidences
            if evidence.seguimiento_id is None
        ]
        return context


class IncidenciaClassificationReviewView(
    AuthenticatedPermissionRequiredMixin,
    FormView,
):
    form_class = ClassificationReviewForm
    permission_required = "incidents.reclassify_incidencia"
    template_name = "incidents/incidencia_reclassification_form.html"

    def get_incident(self):
        if not hasattr(self, "incident"):
            self.incident = get_object_or_404(
                incidents_visible_to(self.request.user),
                folio=self.kwargs["folio"],
            )
        return self.incident

    def get(self, request, *args, **kwargs):
        if not user_can_reclassify(request.user, self.get_incident()):
            raise Http404("La acción no está disponible para esta incidencia.")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        incident = self.get_incident()
        kwargs["current_incident"] = incident
        kwargs["initial"] = {
            **kwargs.get("initial", {}),
            "categoria": incident.categoria_id,
            "ubicacion": incident.ubicacion_id,
            "prioridad": incident.prioridad,
            "motivo": "",
            "expected_state": incident.estado,
            "expected_responsible_id": incident.responsable_id or "",
            "expected_category_id": incident.categoria_id,
            "expected_location_id": incident.ubicacion_id,
            "expected_priority": incident.prioridad,
        }
        return kwargs

    def form_valid(self, form):
        try:
            _incident, history = review_classification(
                incident=self.get_incident(),
                actor=self.request.user,
                category=form.cleaned_data["categoria"],
                location=form.cleaned_data["ubicacion"],
                priority=form.cleaned_data["prioridad"],
                reason=form.cleaned_data["motivo"],
                expected_state=form.cleaned_data["expected_state"],
                expected_responsible_id=form.cleaned_data["expected_responsible_id"],
                expected_category_id=form.cleaned_data["expected_category_id"],
                expected_location_id=form.cleaned_data["expected_location_id"],
                expected_priority=form.cleaned_data["expected_priority"],
            )
        except ClassificationConflict as exc:
            form.add_error(None, exc.messages)
            self.incident = incidents_visible_to(self.request.user).get(
                pk=self.get_incident().pk
            )
            return self.form_invalid(form)
        except ValidationError as exc:
            if hasattr(exc, "message_dict"):
                for field, errors in exc.message_dict.items():
                    form.add_error(field if field in form.fields else None, errors)
            else:
                form.add_error(None, exc.messages)
            return self.form_invalid(form)
        outcome = history.cambios["resultado"].lower()
        messages.success(
            self.request,
            f"La clasificación de {self.get_incident().folio} fue {outcome} correctamente.",
        )
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["incidencia"] = self.get_incident()
        return context

    def get_success_url(self):
        return reverse("incidents:detail", kwargs={"folio": self.get_incident().folio})


class SeguimientoCreateView(AuthenticatedPermissionRequiredMixin, FormView):
    form_class = SeguimientoCreateForm
    permission_required = "incidents.add_seguimientoincidencia"
    template_name = "incidents/seguimiento_form.html"

    def get_incident(self):
        if not hasattr(self, "incident"):
            self.incident = get_object_or_404(
                incidents_visible_to(self.request.user),
                folio=self.kwargs["folio"],
            )
        return self.incident

    def get(self, request, *args, **kwargs):
        if not user_can_add_followup(request.user, self.get_incident()):
            raise Http404("La acción no está disponible para esta incidencia.")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        incident = self.get_incident()
        kwargs["initial"] = {
            **kwargs.get("initial", {}),
            "expected_state": incident.estado,
            "expected_responsible_id": incident.responsable_id or "",
        }
        return kwargs

    def form_valid(self, form):
        try:
            self.object = create_followup(
                incident=self.get_incident(),
                actor=self.request.user,
                description=form.cleaned_data["descripcion"],
                photos=form.cleaned_data["fotografias"],
                expected_state=form.cleaned_data["expected_state"],
                expected_responsible_id=form.cleaned_data["expected_responsible_id"],
            )
        except FollowupConflict as exc:
            form.add_error(None, exc.messages)
            self.incident = incidents_visible_to(self.request.user).get(
                pk=self.get_incident().pk
            )
            return self.form_invalid(form)
        except ValidationError as exc:
            if hasattr(exc, "message_dict"):
                for field, errors in exc.message_dict.items():
                    form.add_error(field if field in form.fields else None, errors)
            else:
                form.add_error(None, exc.messages)
            return self.form_invalid(form)
        messages.success(
            self.request,
            f"El seguimiento de {self.get_incident().folio} fue registrado correctamente.",
        )
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["incidencia"] = self.get_incident()
        return context

    def get_success_url(self):
        return reverse("incidents:detail", kwargs={"folio": self.get_incident().folio})


class EvidenciaCreateView(AuthenticatedPermissionRequiredMixin, FormView):
    form_class = EvidenciaCreateForm
    permission_required = "incidents.add_evidenciafotografica"
    template_name = "incidents/evidencia_form.html"

    def get_incident(self):
        if not hasattr(self, "incident"):
            self.incident = get_object_or_404(
                incidents_visible_to(self.request.user),
                folio=self.kwargs["folio"],
            )
        return self.incident

    def form_valid(self, form):
        incident = self.get_incident()
        try:
            add_evidence(
                incident=incident,
                actor=self.request.user,
                photo=form.cleaned_data["fotografia"],
            )
        except ValidationError as exc:
            form.add_error("fotografia", exc.messages)
            return self.form_invalid(form)
        messages.success(self.request, f"La fotografía fue agregada a {incident.folio}.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["incidencia"] = self.get_incident()
        return context

    def get_success_url(self):
        return reverse("incidents:detail", kwargs={"folio": self.get_incident().folio})


class EvidenciaView(AuthenticatedPermissionRequiredMixin, View):
    permission_required = "incidents.view_evidenciafotografica"

    def get(self, request, folio, pk):
        visible = incidents_visible_to(request.user).filter(folio=folio)
        evidence = get_object_or_404(
            EvidenciaFotografica.objects.select_related("incidencia"),
            pk=pk,
            incidencia__in=visible,
        )
        try:
            extension = "jpg" if evidence.tipo_mime == "image/jpeg" else "png"
            response = FileResponse(
                evidence.archivo.open("rb"),
                content_type=evidence.tipo_mime,
                filename=f"{evidence.incidencia.folio}-{evidence.pk}.{extension}",
            )
        except FileNotFoundError as exc:
            raise Http404("La evidencia no está disponible.") from exc
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class IncidenciaLifecycleView(AuthenticatedPermissionRequiredMixin, FormView):
    template_name = "incidents/incidencia_action_form.html"
    action_key = ""
    action_title = ""
    action_description = ""
    submit_label = "Confirmar"
    success_message = "La incidencia fue actualizada correctamente."

    def get_incident(self):
        if not hasattr(self, "incident"):
            self.incident = get_object_or_404(
                incidents_visible_to(self.request.user),
                folio=self.kwargs["folio"],
            )
        return self.incident

    def get(self, request, *args, **kwargs):
        incident = self.get_incident()
        if not available_actions(request.user, incident).get(self.action_key, False):
            raise Http404("La acción no está disponible para esta incidencia.")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        incident = self.get_incident()
        kwargs["initial"] = {
            **kwargs.get("initial", {}),
            "expected_state": incident.estado,
            "expected_responsible_id": incident.responsable_id or "",
        }
        if issubclass(self.form_class, AssignmentForm):
            kwargs["current_responsible"] = incident.responsable
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "incidencia": self.get_incident(),
                "action_title": self.action_title,
                "action_description": self.action_description,
                "submit_label": self.submit_label,
            }
        )
        return context

    def add_validation_error(self, form, exc):
        if hasattr(exc, "message_dict"):
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            form.add_error(None, exc.messages)

    def form_valid(self, form):
        try:
            self.perform_action(form)
        except LifecycleConflict as exc:
            form.add_error(None, exc.messages)
            self.incident = incidents_visible_to(self.request.user).get(pk=self.get_incident().pk)
            return self.form_invalid(form)
        except ValidationError as exc:
            self.add_validation_error(form, exc)
            return self.form_invalid(form)
        messages.success(self.request, self.success_message.format(folio=self.get_incident().folio))
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("incidents:detail", kwargs={"folio": self.get_incident().folio})


class IncidenciaAssignView(IncidenciaLifecycleView):
    form_class = AssignmentForm
    permission_required = "incidents.assign_incidencia"
    action_key = "assign"
    action_title = "Asignar Responsable"
    action_description = "La incidencia cambiará de Reportada a Asignada."
    submit_label = "Asignar incidencia"
    success_message = "La incidencia {folio} fue asignada correctamente."

    def perform_action(self, form):
        assign_incident(
            incident=self.get_incident(),
            actor=self.request.user,
            responsible=form.cleaned_data["responsable"],
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )


class IncidenciaReassignView(IncidenciaLifecycleView):
    form_class = ReassignmentForm
    permission_required = "incidents.reassign_incidencia"
    action_key = "reassign"
    action_title = "Reasignar Responsable"
    action_description = (
        "Se conservará el Responsable anterior en el historial. Si está en atención, "
        "volverá a Asignada para que el nuevo Responsable inicie explícitamente."
    )
    submit_label = "Confirmar reasignación"
    success_message = "La incidencia {folio} fue reasignada correctamente."

    def perform_action(self, form):
        reassign_incident(
            incident=self.get_incident(),
            actor=self.request.user,
            responsible=form.cleaned_data["responsable"],
            reason=form.cleaned_data["motivo"],
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )


class IncidenciaStartAttentionView(IncidenciaLifecycleView):
    form_class = ConfirmationForm
    permission_required = "incidents.start_attention_incidencia"
    action_key = "start_attention"
    action_title = "Iniciar atención"
    action_description = (
        "Confirme que comenzará la atención. El sistema conservará el primer inicio histórico."
    )
    submit_label = "Iniciar atención"
    success_message = "La atención de {folio} fue iniciada."

    def perform_action(self, form):
        start_attention(
            incident=self.get_incident(),
            actor=self.request.user,
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )


class IncidenciaResolveView(IncidenciaLifecycleView):
    form_class = ResolutionForm
    permission_required = "incidents.resolve_incidencia"
    action_key = "resolve"
    action_title = "Marcar como resuelta"
    action_description = (
        "Declare el resultado de la atención. Dirección Administrativa deberá validarlo para cerrar."
    )
    submit_label = "Marcar como resuelta"
    success_message = "La incidencia {folio} fue declarada resuelta."

    def perform_action(self, form):
        resolve_incident(
            incident=self.get_incident(),
            actor=self.request.user,
            resolution_summary=form.cleaned_data["resumen_resolucion"],
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )


class IncidenciaCloseView(IncidenciaLifecycleView):
    form_class = ConfirmationForm
    permission_required = "incidents.close_incidencia"
    action_key = "close"
    action_title = "Cerrar incidencia"
    action_description = (
        "Confirme que Dirección Administrativa validó la resolución. El cierre será terminal."
    )
    submit_label = "Validar y cerrar"
    success_message = "La incidencia {folio} fue cerrada."

    def perform_action(self, form):
        close_incident(
            incident=self.get_incident(),
            actor=self.request.user,
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )


class IncidenciaCancelView(IncidenciaLifecycleView):
    form_class = ReasonForm
    permission_required = "incidents.cancel_incidencia"
    action_key = "cancel"
    action_title = "Cancelar incidencia"
    action_description = (
        "La cancelación detendrá el ciclo sin eliminar información. No puede aplicarse a una "
        "incidencia resuelta."
    )
    submit_label = "Confirmar cancelación"
    success_message = "La incidencia {folio} fue cancelada."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["initial"] = {**kwargs.get("initial", {}), "motivo": ""}
        return kwargs

    def perform_action(self, form):
        cancel_incident(
            incident=self.get_incident(),
            actor=self.request.user,
            reason=form.cleaned_data["motivo"],
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )


class IncidenciaReturnAttentionView(IncidenciaLifecycleView):
    form_class = ReasonForm
    permission_required = "incidents.return_to_attention_incidencia"
    action_key = "return_to_attention"
    action_title = "Devolver a atención"
    action_description = (
        "La resolución dejará de estar vigente y la incidencia regresará a En atención con el "
        "mismo Responsable."
    )
    submit_label = "Devolver a atención"
    success_message = "La incidencia {folio} fue devuelta a atención."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["initial"] = {**kwargs.get("initial", {}), "motivo": ""}
        return kwargs

    def perform_action(self, form):
        return_to_attention(
            incident=self.get_incident(),
            actor=self.request.user,
            reason=form.cleaned_data["motivo"],
            expected_state=form.cleaned_data["expected_state"],
            expected_responsible_id=form.cleaned_data["expected_responsible_id"],
        )
