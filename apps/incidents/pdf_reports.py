"""Informes PDF de solo lectura para incidencias y gestión administrativa."""

from html import escape
from io import BytesIO
from pathlib import Path
import re

import reportlab
from django.contrib.auth.decorators import login_required, permission_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404
from django.utils import timezone
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .dashboard import build_dashboard
from .forms import DashboardPeriodForm
from .selectors import incidents_visible_to


BLUE = colors.HexColor("#0d6efd")
DARK_BLUE = colors.HexColor("#052c65")
LIGHT_BLUE = colors.HexColor("#e7f1ff")
LIGHT_GRAY = colors.HexColor("#f3f5f7")
MID_GRAY = colors.HexColor("#6c757d")
TEXT = colors.HexColor("#212529")
REPORTLAB_FONTS = Path(reportlab.__file__).resolve().parent / "fonts"
pdfmetrics.registerFont(TTFont("IncidentVera", REPORTLAB_FONTS / "Vera.ttf"))
pdfmetrics.registerFont(TTFont("IncidentVera-Bold", REPORTLAB_FONTS / "VeraBd.ttf"))
pdfmetrics.registerFontFamily("IncidentVera", normal="IncidentVera", bold="IncidentVera-Bold")


def _styles():
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            fontName="IncidentVera-Bold",
            fontSize=18,
            leading=22,
            textColor=DARK_BLUE,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionTitle",
            parent=styles["Heading2"],
            fontName="IncidentVera-Bold",
            fontSize=12,
            leading=15,
            textColor=DARK_BLUE,
            spaceBefore=10,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportSubtitle",
            parent=styles["Heading3"],
            fontName="IncidentVera-Bold",
            fontSize=10,
            leading=13,
            textColor=MID_GRAY,
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="BodySmall",
            parent=styles["BodyText"],
            fontName="IncidentVera",
            fontSize=8.5,
            leading=11,
            textColor=TEXT,
        )
    )
    styles.add(
        ParagraphStyle(
            name="FinePrint",
            parent=styles["BodyText"],
            fontName="IncidentVera",
            fontSize=7.5,
            leading=9.5,
            textColor=MID_GRAY,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableHeader",
            parent=styles["BodyText"],
            fontName="IncidentVera-Bold",
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_LEFT,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCell",
            parent=styles["BodyText"],
            fontName="IncidentVera",
            fontSize=7.5,
            leading=9.5,
            textColor=TEXT,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Notice",
            parent=styles["BodyText"],
            fontName="IncidentVera-Bold",
            fontSize=8,
            leading=10,
            textColor=DARK_BLUE,
            alignment=TA_CENTER,
        )
    )
    return styles


def _text(value, *, default="-"):
    if value in (None, ""):
        return default
    return str(value)


def _paragraph(value, style):
    return Paragraph(escape(_text(value)).replace("\n", "<br/>"), style)


def _local_datetime(value):
    if not value:
        return "-"
    return timezone.localtime(value).strftime("%d/%m/%Y %H:%M")


def _reporter_label(incident):
    if incident.reportante_usuario_id:
        return str(incident.reportante_usuario)
    kind = incident.get_tipo_reportante_display()
    return f"{kind} - {incident.reportante_nombre}" if incident.reportante_nombre else kind


def _safe_filename(value):
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")
    return safe or "incidencia"


def _response(pdf_bytes, filename):
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _page_decorator(canvas, doc, *, report_label, generated_at):
    canvas.saveState()
    width, height = A4
    canvas.setFillColor(DARK_BLUE)
    canvas.setFont("IncidentVera-Bold", 9)
    canvas.drawString(doc.leftMargin, height - 13 * mm, "Gestión de Incidencias")
    canvas.setFillColor(MID_GRAY)
    canvas.setFont("IncidentVera", 7.5)
    canvas.drawRightString(width - doc.rightMargin, height - 13 * mm, report_label)
    canvas.setStrokeColor(BLUE)
    canvas.setLineWidth(0.7)
    canvas.line(doc.leftMargin, height - 16 * mm, width - doc.rightMargin, height - 16 * mm)
    canvas.setStrokeColor(colors.HexColor("#d7dce1"))
    canvas.line(doc.leftMargin, 15 * mm, width - doc.rightMargin, 15 * mm)
    canvas.setFillColor(MID_GRAY)
    canvas.setFont("IncidentVera", 7)
    canvas.drawString(doc.leftMargin, 10 * mm, f"Generado: {_local_datetime(generated_at)}")
    canvas.drawRightString(width - doc.rightMargin, 10 * mm, f"Página {doc.page}")
    canvas.restoreState()


def _document(buffer, *, title, report_label, generated_at):
    return SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=23 * mm,
        bottomMargin=21 * mm,
        title=title,
        author="Gestión de Incidencias",
        subject=report_label,
        pageCompression=0,
    )


def _key_value_table(rows, styles, *, widths=(50 * mm, 125 * mm)):
    data = [
        [
            _paragraph(label, styles["TableCell"]),
            _paragraph(value, styles["TableCell"]),
        ]
        for label, value in rows
    ]
    table = Table(data, colWidths=list(widths), hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("FONTNAME", (0, 0), (0, -1), "IncidentVera-Bold"),
                ("BACKGROUND", (0, 0), (0, -1), LIGHT_GRAY),
                ("TEXTCOLOR", (0, 0), (-1, -1), TEXT),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d7dce1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _data_table(headers, rows, widths, styles):
    data = [[_paragraph(item, styles["TableHeader"]) for item in headers]]
    data.extend([[_paragraph(item, styles["TableCell"]) for item in row] for row in rows])
    table = LongTable(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), DARK_BLUE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d7dce1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GRAY]),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _history_detail(event):
    details = []
    changes = event.cambios or {}
    if changes.get("motivo"):
        details.append(f"Motivo: {changes['motivo']}")
    if changes.get("resumen_resolucion"):
        details.append(f"Resultado: {changes['resumen_resolucion']}")
    if event.tipo_evento == "CLASIFICACION_REVISADA":
        details.append(f"Revisión: {_text(changes.get('resultado')).title()}")
        for label, key, display_key in (
            ("Categoría", "categoria", "nombre"),
            ("Ubicación", "ubicacion", "ruta"),
            ("Prioridad", "prioridad", "etiqueta"),
        ):
            old = (changes.get(f"{key}_anterior") or {}).get(display_key, "-")
            new = (changes.get(f"{key}_nueva") or {}).get(display_key, "-")
            details.append(f"{label}: {old} -> {new}")
    return "\n".join(details) or "-"


def build_incident_pdf(incident, *, generated_at=None):
    generated_at = generated_at or timezone.now()
    styles = _styles()
    buffer = BytesIO()
    doc = _document(
        buffer,
        title=f"Informe {incident.folio}",
        report_label="Informe individual de incidencia",
        generated_at=generated_at,
    )
    story = [
        Paragraph("Informe individual de incidencia", styles["ReportTitle"]),
        Paragraph(f"Folio: {escape(incident.folio)}", styles["ReportSubtitle"]),
        Spacer(1, 3 * mm),
        Table(
            [[Paragraph("Documento institucional de consulta. No debe compartirse sin autorización.", styles["Notice"])]],
            colWidths=[175 * mm],
            style=TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BLUE),
                    ("BOX", (0, 0), (-1, -1), 0.7, BLUE),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ]
            ),
        ),
        Paragraph("Datos de la incidencia", styles["SectionTitle"]),
        _key_value_table(
            [
                ("Título", incident.titulo),
                ("Estado", incident.get_estado_display()),
                ("Prioridad", incident.get_prioridad_display()),
                ("Categoría", incident.categoria.nombre),
                ("Ubicación", incident.ubicacion.ruta),
                ("Persona reportante", _reporter_label(incident)),
                ("Canal de origen", incident.get_canal_origen_display()),
                ("Registrado por", str(incident.registrado_por)),
                ("Responsable actual", str(incident.responsable) if incident.responsable else "Sin asignar"),
                ("Descripción", incident.descripcion),
                ("Evidencias disponibles", str(incident.evidencias.count())),
            ],
            styles,
        ),
        Paragraph("Hitos del ciclo", styles["SectionTitle"]),
        _key_value_table(
            [
                ("Reportada", _local_datetime(incident.reportada_en)),
                ("Primera asignación", _local_datetime(incident.asignada_en)),
                ("Primer inicio histórico", _local_datetime(incident.atencion_iniciada_en)),
                ("Resolución vigente", _local_datetime(incident.resuelta_en)),
                ("Cierre", _local_datetime(incident.cerrada_en)),
                ("Cancelación", _local_datetime(incident.cancelada_en)),
            ],
            styles,
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            "El primer inicio histórico puede corresponder a un Responsable anterior. "
            "Los inicios posteriores, reasignaciones y devoluciones se conservan en el historial.",
            styles["FinePrint"],
        ),
        Paragraph("Seguimientos operativos", styles["SectionTitle"]),
    ]
    followups = list(incident.seguimientos.all())
    if followups:
        story.append(
            _data_table(
                ("Fecha", "Autor", "Responsable al registrar", "Actividad"),
                [
                    (
                        _local_datetime(item.creado_en),
                        str(item.autor),
                        str(item.responsable_al_registrar),
                        item.descripcion,
                    )
                    for item in followups
                ],
                (29 * mm, 36 * mm, 43 * mm, 67 * mm),
                styles,
            )
        )
    else:
        story.append(Paragraph("No se han registrado seguimientos operativos.", styles["BodySmall"]))
    story.append(Paragraph("Historial integral del ciclo", styles["SectionTitle"]))
    history = list(incident.historial.all())
    story.append(
        _data_table(
            ("Fecha", "Evento", "Actor", "Detalle"),
            [
                (
                    _local_datetime(event.creado_en),
                    event.get_tipo_evento_display(),
                    str(event.actor) if event.actor else "Sistema",
                    f"{event.resumen}\n{_history_detail(event)}",
                )
                for event in history
            ],
            (29 * mm, 38 * mm, 36 * mm, 72 * mm),
            styles,
        )
    )
    story.extend(
        [
            Spacer(1, 4 * mm),
            Paragraph(
                "Las fotografías no se incorporan en este documento. Las evidencias deben "
                "consultarse dentro del sistema por una persona autorizada.",
                styles["FinePrint"],
            ),
        ]
    )
    callback = lambda canvas, document: _page_decorator(
        canvas,
        document,
        report_label="Informe individual de incidencia",
        generated_at=generated_at,
    )
    doc.build(story, onFirstPage=callback, onLaterPages=callback)
    return buffer.getvalue()


def _bar_chart(items, *, label_key, value_key, width=175 * mm):
    row_height = 13
    height = max(28, len(items) * row_height + 6)
    drawing = Drawing(width, height)
    maximum = max((item[value_key] for item in items), default=0) or 1
    label_width = 150
    bar_x = label_width + 8
    bar_width = width - bar_x - 28
    for index, item in enumerate(items):
        y = height - ((index + 1) * row_height)
        label = str(item[label_key])
        short_label = label if len(label) <= 30 else f"{label[:27]}..."
        value = item[value_key]
        drawing.add(String(0, y + 2, short_label, fontName="IncidentVera", fontSize=7, fillColor=TEXT))
        drawing.add(Rect(bar_x, y, bar_width, 8, fillColor=LIGHT_GRAY, strokeColor=None))
        drawing.add(
            Rect(
                bar_x,
                y,
                bar_width * (value / maximum),
                8,
                fillColor=BLUE,
                strokeColor=None,
            )
        )
        drawing.add(String(width - 18, y + 2, str(value), fontName="IncidentVera-Bold", fontSize=7, fillColor=TEXT))
    return drawing


def build_dashboard_pdf(data, *, period_label, generated_at=None):
    generated_at = generated_at or timezone.now()
    styles = _styles()
    buffer = BytesIO()
    doc = _document(
        buffer,
        title="Informe administrativo de incidencias",
        report_label="Informe administrativo agregado",
        generated_at=generated_at,
    )
    counts = data["counts"]
    story = [
        Paragraph("Informe administrativo de incidencias", styles["ReportTitle"]),
        Paragraph(escape(period_label), styles["ReportSubtitle"]),
        Spacer(1, 3 * mm),
        Table(
            [[Paragraph("Información agregada. No mide el desempeño individual.", styles["Notice"])]],
            colWidths=[175 * mm],
            style=TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BLUE),
                    ("BOX", (0, 0), (-1, -1), 0.7, BLUE),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ]
            ),
        ),
        Paragraph("Resumen actual de la cohorte", styles["SectionTitle"]),
        _key_value_table(
            [
                ("Total", counts["total"]),
                ("Activas", counts["active"]),
                ("Sin asignar", counts["unassigned"]),
                ("Asignadas", counts["assigned"]),
                ("En atención", counts["in_attention"]),
                ("Resueltas", counts["resolved"]),
                ("Cerradas", counts["closed"]),
                ("Canceladas", counts["cancelled"]),
            ],
            styles,
        ),
        Paragraph("Conteos por estado", styles["SectionTitle"]),
        _bar_chart(data["states"], label_key="label", value_key="total"),
        _data_table(
            ("Estado actual", "Cantidad"),
            [(item["label"], item["total"]) for item in data["states"]],
            (145 * mm, 30 * mm),
            styles,
        ),
        Paragraph("Tiempos básicos", styles["SectionTitle"]),
        _data_table(
            ("Indicador", "Promedio", "Población", "Interpretación y limitación"),
            [
                (
                    metric["label"],
                    f"{metric['average_hours']} horas" if metric["average_hours"] is not None else "Sin datos",
                    f"n={metric['population']}",
                    f"{metric['interpretation']} Limitación: {metric['limitation']}",
                )
                for metric in data["temporal_metrics"]
            ],
            (48 * mm, 27 * mm, 20 * mm, 80 * mm),
            styles,
        ),
        PageBreak(),
        Paragraph("Distribución por categoría", styles["SectionTitle"]),
    ]
    if data["categories"]:
        story.extend(
            [
                _bar_chart(data["categories"], label_key="categoria__nombre", value_key="total"),
                _data_table(
                    ("Categoría actual", "Disponibilidad", "Cantidad"),
                    [
                        (
                            item["categoria__nombre"],
                            "Activa" if item["categoria__activa"] else "Inactiva",
                            item["total"],
                        )
                        for item in data["categories"]
                    ],
                    (110 * mm, 35 * mm, 30 * mm),
                    styles,
                ),
            ]
        )
    else:
        story.append(Paragraph("Sin datos en el periodo.", styles["BodySmall"]))
    story.append(Paragraph("Distribución por ubicación exacta", styles["SectionTitle"]))
    if data["locations"]:
        story.extend(
            [
                _bar_chart(data["locations"], label_key="label", value_key="total"),
                _data_table(
                    ("Ruta de ubicación actual", "Cantidad"),
                    [(item["label"], item["total"]) for item in data["locations"]],
                    (145 * mm, 30 * mm),
                    styles,
                ),
            ]
        )
    else:
        story.append(Paragraph("Sin datos en el periodo.", styles["BodySmall"]))
    story.extend(
        [
            Paragraph("Limitaciones metodológicas", styles["SectionTitle"]),
            Paragraph(
                "El periodo selecciona incidencias por fecha de reporte. Los conteos y "
                "clasificaciones representan su situación actual y no reconstruyen el estado "
                "histórico al cierre del periodo. Los valores nulos se excluyen de cada promedio. "
                "El primer inicio histórico puede corresponder a un Responsable anterior. Estos "
                "indicadores describen la gestión agregada y no deben utilizarse para evaluar ni "
                "comparar el desempeño individual.",
                styles["BodySmall"],
            ),
        ]
    )
    callback = lambda canvas, document: _page_decorator(
        canvas,
        document,
        report_label="Informe administrativo agregado",
        generated_at=generated_at,
    )
    doc.build(story, onFirstPage=callback, onLaterPages=callback)
    return buffer.getvalue()


def _period_label(start_date, end_date):
    if start_date and end_date:
        return f"Del {start_date:%d/%m/%Y} al {end_date:%d/%m/%Y}"
    if start_date:
        return f"Desde el {start_date:%d/%m/%Y}"
    if end_date:
        return f"Hasta el {end_date:%d/%m/%Y}"
    return "Todo el historial disponible"


@login_required
@permission_required("incidents.view_incidencia", raise_exception=True)
def incident_pdf_report(request, folio):
    incident = get_object_or_404(
        incidents_visible_to(request.user).prefetch_related(
            "evidencias",
            "seguimientos__autor",
            "seguimientos__responsable_al_registrar",
            "historial__actor",
        ),
        folio=folio,
    )
    pdf_bytes = build_incident_pdf(incident)
    return _response(pdf_bytes, f"informe-{_safe_filename(incident.folio)}.pdf")


@login_required
@permission_required("incidents.view_all_incidencias", raise_exception=True)
def dashboard_pdf_report(request):
    form = DashboardPeriodForm(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest("El periodo indicado no es válido.")
    start_date = form.cleaned_data.get("desde")
    end_date = form.cleaned_data.get("hasta")
    data = build_dashboard(
        incidents_visible_to(request.user),
        start_date=start_date,
        end_date=end_date,
    )
    pdf_bytes = build_dashboard_pdf(
        data,
        period_label=_period_label(start_date, end_date),
    )
    return _response(pdf_bytes, "informe-administrativo-incidencias.pdf")
