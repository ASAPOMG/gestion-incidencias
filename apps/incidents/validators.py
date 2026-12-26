from dataclasses import dataclass
from io import BytesIO
import math
from pathlib import Path
from uuid import uuid4
import warnings

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .models import FormatoOrigenEvidencia


register_heif_opener(
    thumbnails=False,
    depth_images=False,
    aux_images=False,
    decode_threads=1,
)


@dataclass(frozen=True)
class ProcessedPhoto:
    content: ContentFile
    original_name: str
    mime_type: str
    size: int
    source_format: str


ACCEPTED_SOURCE_FORMATS = {
    "JPEG": FormatoOrigenEvidencia.JPEG,
    "PNG": FormatoOrigenEvidencia.PNG,
    "HEIF": FormatoOrigenEvidencia.HEIF,
    "HEIC": FormatoOrigenEvidencia.HEIF,
    "WEBP": FormatoOrigenEvidencia.WEBP,
}


def _safe_original_name(uploaded_file):
    raw_name = Path(uploaded_file.name or "fotografia").name
    return (
        "".join(
            character
            for character in raw_name
            if character.isalnum() or character in {".", "-", "_", " "}
        ).strip()[:255]
        or "fotografia"
    )


def _pixel_only_image(image):
    has_alpha = image.mode in {"RGBA", "LA"} or (
        image.mode == "P" and "transparency" in image.info
    )
    target_mode = "RGBA" if has_alpha else "RGB"
    converted = image.convert(target_mode)

    icc_profile = image.info.get("icc_profile")
    if icc_profile and target_mode == "RGB":
        try:
            converted = ImageCms.profileToProfile(
                converted,
                ImageCms.ImageCmsProfile(BytesIO(icc_profile)),
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            )
        except (OSError, ValueError, ImageCms.PyCMSError):
            # Un perfil inválido no se copia; los píxeles ya se convirtieron a RGB.
            pass

    return Image.frombytes(converted.mode, converted.size, converted.tobytes())


def _resolution_limit_error():
    maximum_megapixels = settings.INCIDENT_IMAGE_MAX_PIXELS / 1_000_000
    formatted_limit = f"{maximum_megapixels:g}"
    return ValidationError(
        "La fotografía supera la resolución máxima permitida de "
        f"{formatted_limit} MP. Seleccione una imagen de menor resolución."
    )


def _fit_within_pixel_limit(image, max_pixels):
    current_pixels = image.width * image.height
    if current_pixels <= max_pixels:
        return image

    scale = math.sqrt(max_pixels / current_pixels)
    target_width = max(1, round(image.width * scale))
    target_height = max(1, round(image.height * scale))
    while target_width * target_height > max_pixels:
        if target_width >= target_height:
            target_width -= 1
        else:
            target_height -= 1
    return image.resize(
        (target_width, target_height),
        Image.Resampling.LANCZOS,
        reducing_gap=3.0,
    )


def process_photo(uploaded_file):
    if not uploaded_file or uploaded_file.size <= 0:
        raise ValidationError("Debe seleccionar una fotografía válida.")
    if uploaded_file.size > settings.INCIDENT_IMAGE_MAX_BYTES:
        raise ValidationError("La fotografía supera el tamaño máximo permitido de 5 MiB.")

    original_name = _safe_original_name(uploaded_file)
    raw = uploaded_file.read()
    uploaded_file.seek(0)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as probe:
                source_format = (probe.format or "").upper()
                if source_format not in ACCEPTED_SOURCE_FORMATS:
                    raise ValidationError(
                        "El contenido debe ser una fotografía JPEG, PNG, HEIC/HEIF o WebP."
                    )
                if source_format == "WEBP" and getattr(probe, "n_frames", 1) != 1:
                    raise ValidationError("No se permiten fotografías WebP animadas.")
                if probe.width * probe.height > settings.INCIDENT_IMAGE_MAX_PIXELS:
                    raise _resolution_limit_error()
                probe.verify()

            with Image.open(BytesIO(raw)) as source:
                source_format = (source.format or "").upper()
                if source_format == "WEBP" and getattr(source, "n_frames", 1) != 1:
                    raise ValidationError("No se permiten fotografías WebP animadas.")
                source.seek(0)
                source.load()
                image = ImageOps.exif_transpose(source)
                image.load()
                if image.width * image.height > settings.INCIDENT_IMAGE_MAX_PIXELS:
                    raise _resolution_limit_error()
                resized = _fit_within_pixel_limit(
                    image,
                    settings.INCIDENT_IMAGE_MAX_OUTPUT_PIXELS,
                )
                normalized = _pixel_only_image(resized)

        output = BytesIO()
        if normalized.mode == "RGBA":
            normalized.save(output, format="PNG", optimize=True)
            extension, mime_type = "png", "image/png"
        else:
            normalized.save(output, format="JPEG", quality=90, optimize=True)
            extension, mime_type = "jpg", "image/jpeg"
    except ValidationError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
    ) as exc:
        raise ValidationError("El archivo no contiene una fotografía válida.") from exc

    safe_bytes = output.getvalue()
    if len(safe_bytes) > settings.INCIDENT_IMAGE_MAX_BYTES:
        raise ValidationError("La fotografía procesada supera el tamaño máximo permitido de 5 MiB.")

    filename = f"{uuid4()}.{extension}"
    return ProcessedPhoto(
        content=ContentFile(safe_bytes, name=filename),
        original_name=original_name,
        mime_type=mime_type,
        size=len(safe_bytes),
        source_format=ACCEPTED_SOURCE_FORMATS[source_format],
    )
