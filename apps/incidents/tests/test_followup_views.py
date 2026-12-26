import shutil
import tempfile

from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Usuario
from apps.accounts.roles import (
    ROLE_ADMINISTRADOR,
    ROLE_DIRECCION,
    ROLE_REPORTANTE,
    ROLE_RESPONSABLE,
    synchronize_roles_and_permissions,
)
from apps.catalogs.models import Categoria, Ubicacion

from ..followups import create_followup
from ..lifecycle import assign_incident, reassign_incident, start_attention
from ..models import EstadoIncidencia, Prioridad, SeguimientoIncidencia
from ..services import create_incident
from .helpers import photo_upload


class FollowupViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        synchronize_roles_and_permissions()
        cls.reporter = Usuario.objects.create_user(username="followup-view-reporter")
        cls.reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.other_reporter = Usuario.objects.create_user(username="followup-view-other")
        cls.other_reporter.groups.add(Group.objects.get(name=ROLE_REPORTANTE))
        cls.direction = Usuario.objects.create_user(username="followup-view-direction")
        cls.direction.groups.add(Group.objects.get(name=ROLE_DIRECCION))
        cls.responsible_a = Usuario.objects.create_user(username="followup-view-responsible-a")
        cls.responsible_a.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.responsible_b = Usuario.objects.create_user(username="followup-view-responsible-b")
        cls.responsible_b.groups.add(Group.objects.get(name=ROLE_RESPONSABLE))
        cls.admin = Usuario.objects.create_user(username="followup-view-admin")
        cls.admin.groups.add(Group.objects.get(name=ROLE_ADMINISTRADOR))
        cls.category = Categoria.objects.get(nombre="Infraestructura")
        cls.location = Ubicacion.objects.create(nombre="Ubicación sintética UI Sprint 4")

    def setUp(self):
        self.media_dir = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_dir)
        self.override.enable()
        self.incident = create_incident(
            actor=self.reporter,
            title="Incidencia sintética para seguimiento",
            description="Descripción controlada para pruebas de interfaz.",
            category=self.category,
            location=self.location,
            priority=Prioridad.ALTA,
            photo=None,
        )
        self.incident = assign_incident(
            incident=self.incident,
            actor=self.direction,
            responsible=self.responsible_a,
            expected_state=EstadoIncidencia.REPORTADA,
            expected_responsible_id=None,
        )
        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_a,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_a.pk,
        )

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_dir, ignore_errors=True)

    def followup_url(self):
        return reverse("incidents:followup-create", args=[self.incident.folio])

    def post_data(self, **overrides):
        data = {
            "descripcion": "Se revisó la conexión y se ajustó el cableado.",
            "expected_state": EstadoIncidencia.EN_ATENCION,
            "expected_responsible_id": str(self.responsible_a.pk),
        }
        data.update(overrides)
        return data

    def test_only_current_responsible_sees_and_opens_contextual_action(self):
        self.client.force_login(self.responsible_a)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertContains(detail, "Registrar avance")
        self.assertEqual(self.client.get(self.followup_url()).status_code, 200)

        for actor in (self.reporter, self.direction, self.admin):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
                self.assertNotContains(detail, "Registrar avance")
                self.assertEqual(self.client.get(self.followup_url()).status_code, 403)

    def test_zero_photos_post_redirects_and_preserves_state(self):
        self.client.force_login(self.responsible_a)
        response = self.client.post(self.followup_url(), self.post_data())
        self.assertRedirects(
            response,
            reverse("incidents:detail", args=[self.incident.folio]),
        )
        followup = self.incident.seguimientos.get()
        self.assertEqual(followup.evidencias.count(), 0)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.estado, EstadoIncidencia.EN_ATENCION)

    def test_view_accepts_three_files_and_rejects_four(self):
        self.client.force_login(self.responsible_a)
        response = self.client.post(
            self.followup_url(),
            {**self.post_data(), "fotografias": [photo_upload(f"tres-{i}.jpg") for i in range(3)]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.incident.seguimientos.get().evidencias.count(), 3)

        response = self.client.post(
            self.followup_url(),
            {
                **self.post_data(descripcion="Intento con cuatro fotografías."),
                "fotografias": [photo_upload(f"cuatro-{i}.jpg") for i in range(4)],
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "máximo 3 fotografías")
        self.assertEqual(self.incident.seguimientos.count(), 1)

    def test_reporter_and_direction_can_consult_followup_and_private_evidence(self):
        followup = create_followup(
            incident=self.incident,
            actor=self.responsible_a,
            description="Actividad visible dentro del alcance autorizado.",
            photos=[photo_upload("visible.jpg")],
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        evidence = followup.evidencias.get()
        for actor in (self.reporter, self.direction, self.admin):
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
                self.assertContains(detail, "Actividad visible")
                image = self.client.get(
                    reverse("incidents:evidence", args=[self.incident.folio, evidence.pk])
                )
                self.assertEqual(image.status_code, 200)
                self.assertEqual(image["Cache-Control"], "private, no-store")

        self.client.force_login(self.other_reporter)
        self.assertEqual(
            self.client.get(reverse("incidents:detail", args=[self.incident.folio])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("incidents:evidence", args=[self.incident.folio, evidence.pk])
            ).status_code,
            404,
        )

    def test_form_ignores_actor_responsible_incident_and_state_manipulation(self):
        self.client.force_login(self.responsible_a)
        response = self.client.post(
            self.followup_url(),
            self.post_data(
                expected_state=EstadoIncidencia.CERRADA,
                autor=self.direction.pk,
                responsable_al_registrar=self.responsible_b.pk,
                incidencia=999999,
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "cambió mientras registraba")
        self.assertFalse(self.incident.seguimientos.exists())

    def test_form_escapes_description_and_keeps_followup_separate_from_history(self):
        self.client.force_login(self.responsible_a)
        response = self.client.post(
            self.followup_url(),
            self.post_data(descripcion="<script>alert('x')</script>Actividad segura"),
        )
        self.assertEqual(response.status_code, 302)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertNotContains(detail, "<script>alert('x')</script>Actividad segura", html=False)
        self.assertContains(
            detail,
            "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;Actividad segura",
            html=False,
        )
        self.assertContains(detail, "Historial del ciclo de vida")

    def test_reassignment_removes_old_responsible_access_and_new_one_must_start(self):
        create_followup(
            incident=self.incident,
            actor=self.responsible_a,
            description="Seguimiento del Responsable anterior.",
            photos=[],
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.incident = reassign_incident(
            incident=self.incident,
            actor=self.direction,
            responsible=self.responsible_b,
            reason="Reasignación controlada.",
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )

        self.client.force_login(self.responsible_a)
        self.assertEqual(
            self.client.get(reverse("incidents:detail", args=[self.incident.folio])).status_code,
            404,
        )
        self.client.force_login(self.responsible_b)
        assigned_detail = self.client.get(
            reverse("incidents:detail", args=[self.incident.folio])
        )
        self.assertContains(assigned_detail, "Seguimiento del Responsable anterior")
        self.assertNotContains(assigned_detail, "Registrar avance")

        self.incident = start_attention(
            incident=self.incident,
            actor=self.responsible_b,
            expected_state=EstadoIncidencia.ASIGNADA,
            expected_responsible_id=self.responsible_b.pk,
        )
        active_detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertContains(active_detail, "Registrar avance")

    def test_no_edit_or_delete_routes_exist(self):
        followup = create_followup(
            incident=self.incident,
            actor=self.responsible_a,
            description="Registro inmutable.",
            photos=[],
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        self.client.force_login(self.responsible_a)
        for path in (
            f"/incidencias/{self.incident.folio}/seguimientos/{followup.pk}/editar/",
            f"/incidencias/{self.incident.folio}/seguimientos/{followup.pk}/eliminar/",
        ):
            self.assertEqual(self.client.post(path).status_code, 404)

    def test_general_gallery_does_not_duplicate_followup_evidence(self):
        followup = create_followup(
            incident=self.incident,
            actor=self.responsible_a,
            description="Evidencia ligada al avance.",
            photos=[photo_upload("seguimiento.jpg")],
            expected_state=EstadoIncidencia.EN_ATENCION,
            expected_responsible_id=self.responsible_a.pk,
        )
        evidence_url = reverse(
            "incidents:evidence",
            args=[self.incident.folio, followup.evidencias.get().pk],
        )
        self.client.force_login(self.responsible_a)
        detail = self.client.get(reverse("incidents:detail", args=[self.incident.folio]))
        self.assertEqual(detail.content.decode().count(evidence_url), 1)
