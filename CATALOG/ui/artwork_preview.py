"""Dialogs for looking at, adjusting and applying one cover."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QMessageBox, QProgressBar, QSlider, QTableWidget,
                               QTableWidgetItem, QWidget)

from services import artwork_apply
from services.artwork_manager import Adjustment, render_for_files
from ui import theme
from ui.context import Context
from ui.images import to_qimage
from ui.review_dialog import backup_choice
from ui.settings_page import embed_options
from ui.widgets.common import Cover, button, column, label, row, title
from utils.text import format_size, plural


class ImageView(QWidget):
    def __init__(self):
        super().__init__()
        self.pixmap, self.text = QPixmap(), "Loading"
        self.setMinimumSize(420, 420)

    def set_image(self, image: QImage) -> None:
        self.pixmap = QPixmap.fromImage(image)
        self.update()

    def target(self) -> QRectF:
        size = self.pixmap.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        size = size.boundedTo(self.pixmap.size()) if self.pixmap.width() > 300 else size
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(theme.INK))
        if self.pixmap.isNull():
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)
        else:
            painter.drawPixmap(self.target(), self.pixmap, QRectF(self.pixmap.rect()))


class PreviewDialog(QDialog):
    """A large look at one cover. `load` runs in the background and returns image bytes."""

    def __init__(self, parent, context: Context, heading: str, facts: str, load, use=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Artwork preview")
        self.resize(820, 900)
        layout = column(self, (20, 18, 20, 16))
        name = title(heading, 21)
        name.setWordWrap(True)
        layout.addWidget(name)
        layout.addWidget(label(facts, "muted", wrap=True))
        self.view = ImageView()
        layout.addWidget(self.view, 1)
        close = button("Close", self.reject)
        choose = button("Use this cover", self.accept, "primary") if use else None
        layout.addLayout(row(None, close, *([choose] if choose else [])))
        if use:
            self.accepted.connect(use)
        self.task = context.tasks.start(lambda task: to_qimage(load(task), 2400), self.view.set_image, self._failed)
        self.finished.connect(lambda _: self.task.cancel())

    def _failed(self, error: Exception) -> None:
        self.view.text = str(error)
        self.view.update()


class CropView(ImageView):
    """Drag inside the frame to move it; the size comes from the slider or the mouse wheel."""
    changed = Signal()
    zoomed = Signal(int)

    def __init__(self, image: QImage):
        super().__init__()
        self.set_image(image)
        self.square, self.scale = True, 1.0
        self.center = QPointF(.5, .5)
        self.grab_at: QPointF | None = None
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def frame(self) -> QRectF:
        """The crop in image coordinates from 0 to 1."""
        width, height = self.pixmap.width(), self.pixmap.height()
        side = min(width, height) * self.scale
        w, h = (side / width, side / height) if self.square else (self.scale, self.scale)
        x = min(max(self.center.x() - w / 2, 0), 1 - w)
        y = min(max(self.center.y() - h / 2, 0), 1 - h)
        return QRectF(x, y, w, h)

    def set_scale(self, percent: int) -> None:
        self.scale = max(.1, min(1.0, percent / 100))
        self._update()

    def _update(self) -> None:
        self.center = self.frame().center()
        self.changed.emit()
        self.update()

    def wheelEvent(self, event):
        self.zoomed.emit(round(self.scale * 100) + (4 if event.angleDelta().y() > 0 else -4))

    def mousePressEvent(self, event):
        self.grab_at = event.position()

    def mouseReleaseEvent(self, _):
        self.grab_at = None

    def mouseMoveEvent(self, event):
        if self.grab_at is not None:
            area, moved = self.target(), event.position() - self.grab_at
            self.center += QPointF(moved.x() / area.width(), moved.y() / area.height())
            self.grab_at = event.position()
            self._update()

    def paintEvent(self, event):
        super().paintEvent(event)
        area, crop = self.target(), self.frame()
        box = QRectF(area.x() + crop.x() * area.width(), area.y() + crop.y() * area.height(),
                     crop.width() * area.width(), crop.height() * area.height())
        painter, shade = QPainter(self), QColor(15, 32, 39, 190)
        painter.fillRect(QRectF(area.left(), area.top(), area.width(), box.top() - area.top()), shade)
        painter.fillRect(QRectF(area.left(), box.bottom(), area.width(), area.bottom() - box.bottom()), shade)
        painter.fillRect(QRectF(area.left(), box.top(), box.left() - area.left(), box.height()), shade)
        painter.fillRect(QRectF(box.right(), box.top(), area.right() - box.right(), box.height()), shade)
        painter.setPen(QPen(QColor(theme.LABEL), 2))
        painter.drawRect(box)


class AdjustDialog(QDialog):
    """Crop and resize into a new saved version."""

    def __init__(self, parent, item: dict, image: QImage, save):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.item, self.save = item, save
        self.full = (item["width"], item["height"])
        if (image.width() > image.height()) != (self.full[0] > self.full[1]):
            self.full = self.full[::-1]          # the photo carries a rotation flag
        self.setWindowTitle("Adjust cover")
        self.resize(720, 820)
        layout = column(self, (20, 18, 20, 16))
        layout.addWidget(title("Adjust cover", 21))
        layout.addWidget(label("Saves a new version. The original image stays as it is.", "muted"))
        self.view = CropView(image)
        layout.addWidget(self.view, 1)
        self.square = QCheckBox("Crop to a square")
        self.square.setChecked(True)
        self.square.toggled.connect(self._square)
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(10, 100)
        self.zoom.setValue(100)
        self.zoom.valueChanged.connect(self.view.set_scale)
        self.view.zoomed.connect(self.zoom.setValue)
        layout.addLayout(row(self.square, label("Area"), self.zoom, spacing=14))
        self.size = QComboBox()
        self.size.addItem("Keep all pixels", None)
        for pixels in (1500, 1200, 1000, 600, 500, 300):
            self.size.addItem(f"At most {pixels} pixels", pixels)
        self.result = label("", "muted")
        self.view.changed.connect(self._describe)
        self.size.currentIndexChanged.connect(lambda _: self._describe())
        layout.addLayout(row(self.size, self.result, None, button("Cancel", self.reject),
                             button("Save new version", self._save, "primary")))
        self._describe()

    def _square(self, on: bool) -> None:
        self.view.square = on
        self.view._update()

    def _box(self) -> tuple[int, int, int, int]:
        crop, (width, height) = self.view.frame(), self.full
        left, top = round(crop.x() * width), round(crop.y() * height)
        w, h = max(1, round(crop.width() * width)), max(1, round(crop.height() * height))
        if self.view.square:
            w = h = min(w, h, width - left, height - top)
        return left, top, min(width, left + w), min(height, top + h)

    def _describe(self) -> None:
        left, top, right, bottom = self._box()
        w, h = right - left, bottom - top
        limit = self.size.currentData()
        if limit and max(w, h) > limit:
            w, h = round(w * limit / max(w, h)), round(h * limit / max(w, h))
        self.result.setText(f"Result: {w} × {h}")

    def _save(self) -> None:
        self.save(Adjustment(self._box(), self.size.currentData()))
        self.accept()


class ApplyDialog(QDialog):
    """Dry run first, then explicit approval, before any music file is written."""

    def __init__(self, parent, context: Context, album: dict, item: dict):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.context, self.album, self.item = context, album, item
        self.picture: bytes | None = None
        self.request, self.task = 0, None
        self.setWindowTitle("Apply to album")
        self.resize(860, 680)
        layout = column(self, (22, 20, 22, 18))
        self.cover = Cover(170)
        self.size, self.kind, self.quality = embed_options(context.db)
        heading = title(f"Put this cover in {album['title']}", 21)
        heading.setWordWrap(True)
        self.facts = label("", "muted")
        side = column(margins=(12, 0, 0, 0), spacing=8)
        side.addWidget(heading)
        side.addWidget(label(album["artist"]))
        self.backup = backup_choice(context.db)
        side.addLayout(row(self.size, self.kind, self.quality, self.backup, None))
        side.addWidget(self.facts)
        side.addWidget(label("Only the cover inside each file changes. Each file is backed up first and its audio "
                             "is checked. You can undo this with Restore original.", "muted", wrap=True))
        side.addStretch(1)
        head = row(self.cover)
        head.addLayout(side, 1)
        layout.addLayout(head)
        self.files = QTableWidget(0, 2)
        self.files.setHorizontalHeaderLabels(["File", "What will happen"])
        self.files.verticalHeader().hide()
        self.files.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.files.setColumnWidth(0, 500)
        self.files.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.files, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.approve = QCheckBox("")
        self.approve.toggled.connect(lambda _: self._ready())
        self.close_button = button("Close", self.reject)
        self.go = button("Apply to album", self._apply, "primary", enabled=False)
        layout.addLayout(row(self.approve, None, self.close_button, self.go))
        for box in (self.size, self.kind, self.quality):
            box.currentIndexChanged.connect(lambda _: self._render())
        self._render()

    def _render(self) -> None:
        self.request += 1
        self.picture = None
        self.approve.setChecked(False)
        self.quality.setEnabled(self.kind.currentData() == "JPEG")
        self._ready()
        self.facts.setText("Preparing the cover")
        request, size = self.request, self.size.currentData()
        pixels, kind, quality = None if size == "original" else int(size), self.kind.currentData(), \
            int(self.quality.currentData())

        def work(_):
            picture = render_for_files(self.context.artwork.data(self.item), pixels, kind, quality)
            return picture, to_qimage(picture), artwork_apply.plan(self.context.db, self.album["id"], picture)

        self.context.tasks.start(work, lambda result: request == self.request and self._show(*result),
                                 lambda error: request == self.request and self.facts.setText(str(error)))

    def _show(self, picture: bytes, image: QImage, steps: list[dict]) -> None:
        self.picture = picture
        self.cover.set(QPixmap.fromImage(image))
        changing = [s for s in steps if not s["skip"]]
        self.facts.setText(f"{image.width()} × {image.height()} {self.kind.currentData()}, "
                           f"{format_size(len(picture))} in each file. "
                           f"Full backups need {format_size(sum(s['size'] for s in changing))}.")
        self.files.setRowCount(len(steps))
        for index, step in enumerate(steps):
            text = step["skip"] or ("Replace the cover" if step["art_hash"] else "Add the cover")
            for place, value in enumerate((Path(step["path"]).name, text)):
                cell = QTableWidgetItem(value)
                cell.setToolTip(step["path"])
                if step["skip"]:
                    cell.setForeground(QColor(theme.MUTED))
                self.files.setItem(index, place, cell)
        self.approve.setText(f"Yes, change {plural(len(changing), 'music file')}")
        self.approve.setEnabled(bool(changing))
        self._ready()

    def _ready(self) -> None:
        self.go.setEnabled(self.picture is not None and self.approve.isChecked() and self.task is None)

    def _apply(self) -> None:
        compact = self.backup.currentData() == "compact"
        for widget in (self.size, self.kind, self.quality, self.backup, self.approve, self.go):
            widget.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.close_button.setText("Stop after this file")
        picture = self.picture

        def work(task):
            return artwork_apply.apply(self.context.db, self.album["id"], picture, task.cancelled,
                                       lambda *step: task.post(self._progress, *step), compact)

        self.context.files_changing()
        self.task = self.context.tasks.start(work, self._done, self._failed, critical=True)

    def _progress(self, done: int, total: int, name: str) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        self.facts.setText(f"File {done} of {total}: {name}")

    def _done(self, report: artwork_apply.ApplyReport) -> None:
        self.task = None
        super().accept()
        show_report(self.parent(), report, "changed", "The new cover is in")
        self.context.artwork_changed.emit(self.album["id"])

    def _failed(self, error: Exception) -> None:
        self.task = None
        self.close_button.setText("Close")
        self.facts.setText(str(error))

    def reject(self) -> None:
        if self.task:                 # Escape and the window's X stop the work but wait for its report
            self.task.cancel()
            self.close_button.setEnabled(False)
            return
        super().reject()

    def closeEvent(self, event):
        if self.task:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def show_report(parent, report: artwork_apply.ApplyReport, verb: str, lead: str,
                heading: str = "Artwork") -> None:
    text = f"{lead} {plural(report.changed, 'file')}."
    if report.cancelled:
        text += "\nYou stopped before the end, so the remaining files are as they were."
    if report.failed:
        text += f"\n\n{plural(len(report.failed), 'file')} could not be {verb}:\n" + "\n".join(
            f"{Path(path).name}: {reason}" for path, reason in report.failed[:12])
    box = QMessageBox(QMessageBox.Icon.Warning if report.failed else QMessageBox.Icon.Information,
                      heading, text, parent=parent)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
