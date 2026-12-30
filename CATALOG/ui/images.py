"""Turn image bytes into Qt images. Decoding goes through the same checks as stored artwork."""
from __future__ import annotations

from PIL import Image, ImageOps
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from services.artwork_manager import open_image


def to_qimage(data: bytes, limit: int | None = None) -> QImage:
    image = ImageOps.exif_transpose(open_image(data))
    if limit:
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    return as_qimage(image)


def as_qimage(image: Image.Image) -> QImage:
    rgba = image.convert("RGBA")
    return QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()


def png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())
