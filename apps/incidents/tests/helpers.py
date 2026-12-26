from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from pillow_heif import register_heif_opener


register_heif_opener(thumbnails=False, depth_images=False, aux_images=False, decode_threads=1)


def photo_upload(
    name="evidencia.jpg",
    image_format="JPEG",
    with_exif=False,
    color=(30, 100, 180),
    mode="RGB",
    orientation=None,
    size=(64, 48),
):
    image = Image.new(mode, size, color=color)
    output = BytesIO()
    kwargs = {}
    if with_exif or orientation:
        exif = Image.Exif()
        if with_exif:
            exif[0x010E] = "metadato-que-debe-eliminarse"
        if orientation:
            exif[0x0112] = orientation
        kwargs["exif"] = exif
    image.save(output, format=image_format, **kwargs)
    mime = {
        "JPEG": "image/jpeg",
        "PNG": "image/png",
        "WEBP": "image/webp",
        "HEIF": "image/heif",
    }[image_format]
    return SimpleUploadedFile(name, output.getvalue(), content_type=mime)


def animated_webp_upload(name="animada.webp"):
    frames = [Image.new("RGB", (32, 32), color) for color in ((255, 0, 0), (0, 0, 255))]
    output = BytesIO()
    frames[0].save(output, format="WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0)
    return SimpleUploadedFile(name, output.getvalue(), content_type="image/webp")
