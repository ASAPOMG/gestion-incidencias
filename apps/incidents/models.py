import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Prioridad(models.TextChoices):
    BAJA = "BAJA", "Baja"
    MEDIA = "MEDIA", "Media"
    ALTA = "ALTA", "Alta"
    CRITICA = "CRITICA", "Crítica"


class EstadoIncidencia(models.TextChoices):
    REPORTADA = "REPORTADA", "Reportada"
    ASIGNADA = "ASIGNADA", "Asignada"
    EN_ATENCION = "EN_ATENCION", "En atención"
    RESUELTA = "RESUELTA", "Resuelta"
    CERRADA = "CERRADA", "Cerrada"
    CANCELADA = "CANCELADA", "Cancelada"


ACTIVE_INCIDENT_STATES = (
    EstadoIncidencia.REPORTADA,
    EstadoIncidencia.ASIGNADA,
    EstadoIncidencia.EN_ATENCION,
    EstadoIncidencia.RESUELTA,
)


class TipoPersonaReportante(models.TextChoices):
    USUARIO_AUTENTICADO = "USUARIO_AUTENTICADO", "Usuario autenticado"
    ALUMNO = "ALUMNO", "Alumno"
    DOCENTE = "DOCENTE", "Docente"
    PERSONAL = "PERSONAL", "Personal de la organización"
    OTRO = "OTRO", "Otra persona"
    NO_IDENTIFICADO = "NO_IDENTIFICADO", "No identificado"


class CanalOrigen(models.TextChoices):
    SISTEMA = "SISTEMA", "Registro directo en el sistema"
    PRESENCIAL = "PRESENCIAL", "Presencial"
    WHATSAPP = "WHATSAPP", "WhatsApp"
    LLAMADA = "LLAMADA", "Llamada"
    COMUNICACION_INTERNA = "COMUNICACION_INTERNA", "Comunicación interna"
    OTRO = "OTRO", "Otro canal"


class FormatoOrigenEvidencia(models.TextChoices):
    JPEG = "JPEG", "JPEG/JPG"
    PNG = "PNG", "PNG"
    HEIF = "HEIF", "HEIC/HEIF"
    WEBP = "WEBP", "WebP"


class TipoEventoHistorial(models.TextChoices):
    CREADA = "CREADA", "Incidencia creada"
    EVIDENCIA_AGREGADA = "EVIDENCIA_AGREGADA", "Evidencia agregada"
    ASIGNADA = "ASIGNADA", "Responsable asignado"
    REASIGNADA = "REASIGNADA", "Responsable reasignado"
    ATENCION_INICIADA = "ATENCION_INICIADA", "Atención iniciada"
    RESUELTA = "RESUELTA", "Incidencia resuelta"
    CERRADA = "CERRADA", "Incidencia cerrada"
    CANCELADA = "CANCELADA", "Incidencia cancelada"
    DEVUELTA_A_ATENCION = "DEVUELTA_A_ATENCION", "Devuelta a atención"
    SEGUIMIENTO_AGREGADO = "SEGUIMIENTO_AGREGADO", "Seguimiento operativo agregado"
    CLASIFICACION_REVISADA = (
        "CLASIFICACION_REVISADA",
        "Clasificación administrativa revisada",
    )


class FolioConsecutivo(models.Model):
    anio = models.PositiveSmallIntegerField("año", primary_key=True)
    ultimo_numero = models.PositiveBigIntegerField("último número", default=0)
    actualizado_en = models.DateTimeField("actualizado en", auto_now=True)

    class Meta:
        verbose_name = "consecutivo de folio"
        verbose_name_plural = "consecutivos de folio"

    def __str__(self):
        return f"{self.anio}: {self.ultimo_numero}"


class IncidenciaQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if "folio" in kwargs:
            raise ValidationError("El folio de una incidencia es inmutable.")
        return super().update(**kwargs)


class Incidencia(models.Model):
    folio = models.CharField("folio", max_length=20, unique=True, editable=False)
    titulo = models.CharField("título", max_length=160)
    descripcion = models.TextField("descripción")
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="registrado por",
        on_delete=models.PROTECT,
        related_name="incidencias_registradas",
    )
    reportante_usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="persona reportante usuaria",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="incidencias_comunicadas",
    )
    tipo_reportante = models.CharField(
        "tipo de persona reportante",
        max_length=24,
        choices=TipoPersonaReportante.choices,
    )
    reportante_nombre = models.CharField(
        "nombre de la persona reportante",
        max_length=120,
        blank=True,
        help_text="Dato opcional; no registrar información de contacto.",
    )
    canal_origen = models.CharField(
        "canal de origen",
        max_length=24,
        choices=CanalOrigen.choices,
    )
    categoria = models.ForeignKey(
        "catalogs.Categoria",
        verbose_name="categoría",
        on_delete=models.PROTECT,
        related_name="incidencias",
    )
    ubicacion = models.ForeignKey(
        "catalogs.Ubicacion",
        verbose_name="ubicación",
        on_delete=models.PROTECT,
        related_name="incidencias",
    )
    prioridad = models.CharField("prioridad propuesta", max_length=8, choices=Prioridad.choices)
    estado = models.CharField(
        "estado",
        max_length=12,
        choices=EstadoIncidencia.choices,
        default=EstadoIncidencia.REPORTADA,
        db_index=True,
    )
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="responsable",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="incidencias_asignadas",
    )
    reportada_en = models.DateTimeField("reportada en", auto_now_add=True, db_index=True)
    asignada_en = models.DateTimeField("asignada en", null=True, blank=True)
    atencion_iniciada_en = models.DateTimeField(
        "primer inicio histórico de atención",
        null=True,
        blank=True,
        help_text=(
            "Primer inicio de atención de la incidencia; puede corresponder a un Responsable anterior."
        ),
    )
    resuelta_en = models.DateTimeField("resuelta en", null=True, blank=True)
    cerrada_en = models.DateTimeField("cerrada en", null=True, blank=True)
    cancelada_en = models.DateTimeField("cancelada en", null=True, blank=True)
    actualizada_en = models.DateTimeField("actualizada en", auto_now=True)

    objects = IncidenciaQuerySet.as_manager()

    class Meta:
        verbose_name = "incidencia"
        verbose_name_plural = "incidencias"
        ordering = ("-reportada_en", "-pk")
        indexes = [
            models.Index(fields=("prioridad", "-reportada_en"), name="inc_prioridad_fecha_idx"),
            models.Index(fields=("registrado_por", "-reportada_en"), name="inc_registrado_fecha_idx"),
            models.Index(fields=("reportante_usuario", "-reportada_en"), name="inc_rep_usuario_fecha_idx"),
            models.Index(fields=("responsable", "-reportada_en"), name="inc_responsable_fecha_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        tipo_reportante=TipoPersonaReportante.USUARIO_AUTENTICADO,
                        reportante_usuario__isnull=False,
                    )
                    | (
                        ~models.Q(tipo_reportante=TipoPersonaReportante.USUARIO_AUTENTICADO)
                        & models.Q(reportante_usuario__isnull=True)
                    )
                ),
                name="inc_reportante_usuario_coherente",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(estado=EstadoIncidencia.REPORTADA, responsable__isnull=True)
                    | models.Q(
                        estado__in=(
                            EstadoIncidencia.ASIGNADA,
                            EstadoIncidencia.EN_ATENCION,
                            EstadoIncidencia.RESUELTA,
                            EstadoIncidencia.CERRADA,
                        ),
                        responsable__isnull=False,
                    )
                    | models.Q(estado=EstadoIncidencia.CANCELADA)
                ),
                name="inc_estado_responsable_coherente",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        estado=EstadoIncidencia.REPORTADA,
                        asignada_en__isnull=True,
                        atencion_iniciada_en__isnull=True,
                        resuelta_en__isnull=True,
                        cerrada_en__isnull=True,
                        cancelada_en__isnull=True,
                    )
                    | models.Q(
                        estado=EstadoIncidencia.ASIGNADA,
                        asignada_en__isnull=False,
                        resuelta_en__isnull=True,
                        cerrada_en__isnull=True,
                        cancelada_en__isnull=True,
                    )
                    | models.Q(
                        estado=EstadoIncidencia.EN_ATENCION,
                        asignada_en__isnull=False,
                        atencion_iniciada_en__isnull=False,
                        resuelta_en__isnull=True,
                        cerrada_en__isnull=True,
                        cancelada_en__isnull=True,
                    )
                    | models.Q(
                        estado=EstadoIncidencia.RESUELTA,
                        asignada_en__isnull=False,
                        atencion_iniciada_en__isnull=False,
                        resuelta_en__isnull=False,
                        cerrada_en__isnull=True,
                        cancelada_en__isnull=True,
                    )
                    | models.Q(
                        estado=EstadoIncidencia.CERRADA,
                        asignada_en__isnull=False,
                        atencion_iniciada_en__isnull=False,
                        resuelta_en__isnull=False,
                        cerrada_en__isnull=False,
                        cancelada_en__isnull=True,
                    )
                    | models.Q(
                        estado=EstadoIncidencia.CANCELADA,
                        resuelta_en__isnull=True,
                        cerrada_en__isnull=True,
                        cancelada_en__isnull=False,
                    )
                ),
                name="inc_estado_fechas_coherente",
            ),
        ]
        permissions = [
            ("view_all_incidencias", "Puede consultar todas las incidencias"),
            ("view_assigned_incidencias", "Puede consultar incidencias asignadas"),
            ("assign_incidencia", "Puede asignar incidencias"),
            ("reassign_incidencia", "Puede reasignar incidencias"),
            ("start_attention_incidencia", "Puede iniciar la atención de incidencias"),
            ("resolve_incidencia", "Puede marcar incidencias como resueltas"),
            ("close_incidencia", "Puede cerrar incidencias"),
            ("cancel_incidencia", "Puede cancelar incidencias"),
            ("return_to_attention_incidencia", "Puede devolver incidencias a atención"),
            ("reclassify_incidencia", "Puede revisar la clasificación de incidencias"),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            previous_folio = type(self).objects.filter(pk=self.pk).values_list("folio", flat=True).first()
            if previous_folio and previous_folio != self.folio:
                raise ValidationError("El folio de una incidencia es inmutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.folio} — {self.titulo}"


def evidence_upload_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"incidencias/{instance.incidencia.reportada_en:%Y/%m}/{instance.pk}.{extension}"


class SeguimientoIncidenciaQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Los seguimientos no pueden modificarse.")

    def delete(self):
        raise ValidationError("Los seguimientos no pueden eliminarse.")


class SeguimientoIncidencia(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    incidencia = models.ForeignKey(
        Incidencia,
        verbose_name="incidencia",
        on_delete=models.CASCADE,
        related_name="seguimientos",
    )
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="autor",
        on_delete=models.PROTECT,
        related_name="seguimientos_registrados",
    )
    responsable_al_registrar = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Responsable al registrar",
        on_delete=models.PROTECT,
        related_name="seguimientos_como_responsable",
    )
    descripcion = models.TextField("descripción de actividades", max_length=2000)
    creado_en = models.DateTimeField("creado en", auto_now_add=True, db_index=True)

    objects = SeguimientoIncidenciaQuerySet.as_manager()

    class Meta:
        verbose_name = "seguimiento de incidencia"
        verbose_name_plural = "seguimientos de incidencias"
        ordering = ("creado_en", "pk")
        indexes = [
            models.Index(
                fields=("incidencia", "creado_en"),
                name="inc_seg_inc_fecha_idx",
            )
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Los seguimientos no pueden modificarse.")
        self.descripcion = (self.descripcion or "").strip()
        if not self.descripcion:
            raise ValidationError({"descripcion": "La descripción de actividades es obligatoria."})
        if len(self.descripcion) > 2000:
            raise ValidationError(
                {"descripcion": "La descripción no puede exceder 2,000 caracteres."}
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Los seguimientos no pueden eliminarse.")

    def __str__(self):
        return f"Seguimiento de {self.incidencia.folio} — {self.creado_en:%Y-%m-%d %H:%M}"


class EvidenciaFotografica(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    incidencia = models.ForeignKey(
        Incidencia,
        verbose_name="incidencia",
        on_delete=models.CASCADE,
        related_name="evidencias",
    )
    seguimiento = models.ForeignKey(
        SeguimientoIncidencia,
        verbose_name="seguimiento",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="evidencias",
    )
    archivo = models.FileField("archivo", upload_to=evidence_upload_path, max_length=255)
    nombre_original = models.CharField("nombre original", max_length=255)
    tipo_mime = models.CharField("tipo MIME", max_length=50)
    formato_origen = models.CharField(
        "formato de origen",
        max_length=8,
        choices=FormatoOrigenEvidencia.choices,
    )
    tamano_bytes = models.PositiveBigIntegerField("tamaño en bytes")
    cargada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="cargada por",
        on_delete=models.PROTECT,
        related_name="evidencias_cargadas",
    )
    creada_en = models.DateTimeField("creada en", auto_now_add=True)

    class Meta:
        verbose_name = "evidencia fotográfica"
        verbose_name_plural = "evidencias fotográficas"
        ordering = ("creada_en", "pk")

    def __str__(self):
        return f"Evidencia de {self.incidencia.folio}"

    def save(self, *args, **kwargs):
        if self.seguimiento_id:
            seguimiento_incidencia_id = (
                SeguimientoIncidencia.objects.filter(pk=self.seguimiento_id)
                .values_list("incidencia_id", flat=True)
                .first()
            )
            if seguimiento_incidencia_id != self.incidencia_id:
                raise ValidationError(
                    "La evidencia y el seguimiento deben pertenecer a la misma incidencia."
                )
        return super().save(*args, **kwargs)


class HistorialIncidenciaQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("El historial de incidencias no puede modificarse.")

    def delete(self):
        raise ValidationError("El historial de incidencias no puede eliminarse.")


class HistorialIncidencia(models.Model):
    incidencia = models.ForeignKey(
        Incidencia,
        verbose_name="incidencia",
        on_delete=models.CASCADE,
        related_name="historial",
    )
    tipo_evento = models.CharField("tipo de evento", max_length=24, choices=TipoEventoHistorial.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="actor",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="historial_incidencias",
    )
    resumen = models.CharField("resumen", max_length=255)
    cambios = models.JSONField("cambios", default=dict, blank=True)
    creado_en = models.DateTimeField("creado en", auto_now_add=True, db_index=True)

    objects = HistorialIncidenciaQuerySet.as_manager()

    class Meta:
        verbose_name = "evento del historial de incidencia"
        verbose_name_plural = "historial de incidencias"
        ordering = ("creado_en", "pk")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("El historial de incidencias no puede modificarse.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("El historial de incidencias no puede eliminarse.")

    def __str__(self):
        return f"{self.incidencia.folio}: {self.get_tipo_evento_display()}"
