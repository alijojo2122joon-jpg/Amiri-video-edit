"""Layer-space Roto Brush / Refine Edge workspace for the desktop editor."""

import copy
import cv2
import numpy as np
from PySide6.QtCore import Qt, Signal, QPointF
from PySide6.QtGui import (
    QImage,
    QPixmap,
    QPainter,
    QPen,
    QColor,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QButtonGroup,
    QSlider,
    QComboBox,
    QSpinBox,
    QDoubleSpinBox,
    QCheckBox,
    QProgressDialog,
    QMessageBox,
    QFormLayout,
    QWidget,
)
from roto import Session, finish


class Canvas(QGraphicsView):
    painted = Signal(object, int, bool)

    def __init__(self):
        super().__init__()
        self.stage = QGraphicsScene(self)
        self.setScene(self.stage)
        self.pix = self.stage.addPixmap(QPixmap())
        self.pix.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setMouseTracking(True)
        self.setBackgroundBrush(QColor("#161619"))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.points = []
        self.hover = None
        self.pan = None
        self.radius = 12
        self.edge = False
        self.subtract = False
        self.locked = False
        self.zoom = 1.0
        self.negative = False
        self.setMinimumSize(310, 220)

    def frame(self, bgr):
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        new = self.pix.pixmap().size().width() != w or self.pix.pixmap().height() != h
        q = QImage(rgb.data, w, h, rgb.strides[0], QImage.Format.Format_RGB888)
        self.pix.setPixmap(QPixmap.fromImage(q))
        self.stage.setSceneRect(0, 0, w, h)
        if new:
            self.fit()
        self.viewport().update()

    def fit(self):
        if not self.pix.pixmap().isNull():
            self.fitInView(self.stage.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom = 1

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.zoom == 1:
            self.fit()

    def wheelEvent(self, ev):
        target = min(
            12, max(1, self.zoom * (1.3 if ev.angleDelta().y() > 0 else 1 / 1.3))
        )
        if target == 1:
            self.fit()
        else:
            self.scale(target / self.zoom, target / self.zoom)
            self.zoom = target
        ev.accept()

    def point(self, ev):
        p = self.mapToScene(ev.position().toPoint())
        return round(p.x()), round(p.y())

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.MiddleButton:
            self.pan = ev.position()
            return
        p = self.point(ev)
        if (
            ev.button() == Qt.MouseButton.LeftButton
            and not self.locked
            and self.stage.sceneRect().contains(QPointF(*p))
        ):
            self.points = [p]
            self.negative = self.subtract or bool(
                ev.modifiers() & Qt.KeyboardModifier.AltModifier
            )
            self.viewport().update()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if self.pan is not None:
            delta = ev.position() - self.pan
            self.pan = ev.position()
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - round(delta.x())
            )
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - round(delta.y())
            )
            return
        self.hover = self.point(ev)
        if self.points:
            self.points.append(self.hover)
        else:
            self.negative = self.subtract or bool(
                ev.modifiers() & Qt.KeyboardModifier.AltModifier
            )
        self.viewport().update()

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.MouseButton.MiddleButton:
            self.pan = None
            return
        if ev.button() == Qt.MouseButton.LeftButton and self.points:
            pts = self.points + [self.point(ev)]
            self.points = []
            self.viewport().update()
            self.painted.emit(pts, self.radius, self.negative)

    def leaveEvent(self, ev):
        self.hover = None
        self.viewport().update()
        super().leaveEvent(ev)

    def drawForeground(self, painter, rect):
        if self.locked:
            return
        color = QColor("#40caff" if self.edge else "#43ed84")
        if self.negative:
            color = QColor("#ff526b")
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.points:
            translucent = QColor(color)
            translucent.setAlpha(145)
            pen = QPen(
                translucent,
                2 * self.radius,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            for a, b in zip(self.points, self.points[1:]):
                painter.drawLine(QPointF(*a), QPointF(*b))
            if len(self.points) == 1:
                painter.drawPoint(QPointF(*self.points[0]))
        if self.hover:
            pen = QPen(color, 1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(*self.hover), self.radius, self.radius)


def show_matte(frame, alpha, mode):
    if mode == "Source":
        return frame
    if mode == "Alpha":
        return cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGR)
    if mode == "Cutout":
        y, x = np.indices(alpha.shape, sparse=True)
        board = np.where((x // 16 + y // 16) % 2, 90, 60)
        a = alpha[:, :, None].astype(np.float32) / 255
        return np.uint8(frame * a + board[:, :, None] * (1 - a))
    out = frame.copy()
    if mode == "Overlay":
        rejected = 1 - alpha.astype(np.float32) / 255
        out = np.uint8(
            frame * (1 - 0.5 * rejected[:, :, None])
            + np.array([115, 30, 160]) * 0.5 * rejected[:, :, None]
        )
    contours, _ = cv2.findContours(
        (alpha >= 128).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )
    cv2.drawContours(out, contours, -1, (235, 65, 215), 1, cv2.LINE_AA)
    return out


class RotoPanel(QDialog):
    def __init__(self, parent, asset, clip, fps, source_us):
        super().__init__(parent)
        self.session = Session(asset, clip, fps)
        s = self.session
        d = s.data
        self.index = int(
            np.clip(round((source_us - s.origin) / s.step), s.first, s.last)
        )
        self.result_roto = None
        self.history = []
        self.redo = []
        self.busy = False
        self.setWindowTitle("Roto Brush & Refine Edge  ·  " + asset["name"])
        self.resize(1060, 730)
        outer = QVBoxLayout(self)
        body = QHBoxLayout()
        outer.addLayout(body, 1)
        self.canvas = Canvas()
        body.addWidget(self.canvas, 1)
        self.canvas.painted.connect(self.paint)
        side = QWidget()
        side.setMaximumWidth(255)
        form = QFormLayout(side)
        body.addWidget(side)
        self.tools = QButtonGroup(self)
        self.rb = QPushButton("Roto Brush")
        self.edge = QPushButton("Refine Edge")
        for b in (self.rb, self.edge):
            b.setCheckable(True)
            self.tools.addButton(b)
            form.addRow(b)
            b.clicked.connect(self.tool_changed)
        self.rb.setChecked(True)
        self.minus = QCheckBox("Subtract  (Alt)")
        form.addRow(self.minus)
        self.minus.toggled.connect(self.tool_changed)
        self.brush = QSpinBox()
        self.brush.setRange(2, 240)
        self.brush.setValue(24)
        self.brush.setSuffix(" px")
        form.addRow("Brush diameter", self.brush)
        self.brush.valueChanged.connect(self.tool_changed)
        self.view = QComboBox()
        self.view.addItems(["Boundary", "Overlay", "Alpha", "Cutout", "Source"])
        form.addRow("View", self.view)
        self.view.currentIndexChanged.connect(self.redraw)
        self.feather = QDoubleSpinBox()
        self.feather.setRange(0, 16)
        self.feather.setSingleStep(0.25)
        self.feather.setSuffix(" px")
        self.feather.setValue(d["matte"]["feather"])
        form.addRow("Feather", self.feather)
        self.shift = QSpinBox()
        self.shift.setRange(-24, 24)
        self.shift.setSuffix(" px")
        self.shift.setValue(d["matte"]["shift"])
        form.addRow("Shift edge", self.shift)
        self.contrast = QSpinBox()
        self.contrast.setRange(10, 300)
        self.contrast.setSuffix(" %")
        self.contrast.setValue(d["matte"]["contrast"])
        form.addRow("Contrast", self.contrast)
        self.chatter = QSpinBox()
        self.chatter.setRange(0, 100)
        self.chatter.setSuffix(" %")
        self.chatter.setValue(d.get("chatter", 35))
        self.chatter.setKeyboardTracking(False)
        self.chatter.valueChanged.connect(self.change_chatter)
        form.addRow("Reduce chatter", self.chatter)
        self.inv = QCheckBox("Invert matte")
        self.inv.setChecked(d["matte"]["invert"])
        form.addRow(self.inv)
        for w in [self.feather, self.shift, self.contrast]:
            w.valueChanged.connect(self.settings)
        self.inv.toggled.connect(self.settings)
        self.undo_b = QPushButton("Undo stroke")
        self.redo_b = QPushButton("Redo stroke")
        form.addRow(self.undo_b, self.redo_b)
        self.undo_b.clicked.connect(lambda: self.undo(False))
        self.redo_b.clicked.connect(lambda: self.undo(True))
        self.freeze_b = QPushButton()
        form.addRow(self.freeze_b)
        self.freeze_b.clicked.connect(self.freeze)
        self.clear_b = QPushButton("Remove roto")
        form.addRow(self.clear_b)
        self.clear_b.clicked.connect(self.clear)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        transport = QHBoxLayout()
        outer.addLayout(transport)

        def btn(text, fn, layout):
            b = QPushButton(text)
            b.clicked.connect(fn)
            layout.addWidget(b)
            return b

        btn("◀", lambda: self.jump(self.index - 1), transport)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(s.first, s.last)
        self.slider.setValue(self.index)
        self.slider.setTracking(False)
        self.slider.valueChanged.connect(self.jump)
        transport.addWidget(self.slider, 1)
        btn("▶", lambda: self.jump(self.index + 1), transport)
        self.frame_label = QLabel()
        transport.addWidget(self.frame_label)
        controls = QHBoxLayout()
        outer.addLayout(controls)
        self.start_b = btn("Set span start", lambda: self.set_span(True), controls)
        self.end_b = btn("Set span end", lambda: self.set_span(False), controls)
        btn("Fit", self.canvas.fit, controls)
        controls.addStretch()
        btn("Cancel", self.reject, controls)
        self.apply_b = btn("Apply", self.apply, controls)
        self.apply_b.setObjectName("primary")
        self.bindings = []
        for shortcut, slot in [
            ("Ctrl+Z", lambda: self.undo(False)),
            ("Ctrl+Shift+Z", lambda: self.undo(True)),
            ("[", lambda: self.brush.setValue(self.brush.value() - 4)),
            ("]", lambda: self.brush.setValue(self.brush.value() + 4)),
            ("Left", lambda: self.jump(self.index - 1)),
            ("Right", lambda: self.jump(self.index + 1)),
        ]:
            key = QShortcut(QKeySequence(shortcut), self)
            key.activated.connect(slot)
            self.bindings.append(key)
        self.tool_changed()
        self.redraw()

    def tool_changed(self, *args):
        self.canvas.radius = max(1, self.brush.value() // 2)
        self.canvas.edge = self.edge.isChecked()
        self.canvas.subtract = self.minus.isChecked()
        self.canvas.viewport().update()
        self.hint.setText(
            "Paint across mixed edges such as hair or fur. Alt erases the refinement band."
            if self.canvas.edge
            else "Paint inside the subject. Alt paints background. Scroll to zoom; middle-drag to pan."
        )

    def settings(self, *args):
        self.session.data["matte"] = dict(
            feather=self.feather.value(),
            shift=self.shift.value(),
            contrast=self.contrast.value(),
            invert=self.inv.isChecked(),
        )
        self.redraw()

    def change_chatter(self, value):
        self.session.data["chatter"] = value
        self.session.data["frames"] = {}
        self.session.cache.clear()
        self.jump(self.index)

    def refresh_controls(self):
        s = self.session
        d = s.data
        frozen = d["frozen"]
        lo, hi = s.span()
        for w in (
            self.rb,
            self.edge,
            self.minus,
            self.chatter,
            self.start_b,
            self.end_b,
        ):
            w.setEnabled(not frozen)
        self.undo_b.setEnabled(bool(self.history) and not frozen)
        self.redo_b.setEnabled(bool(self.redo) and not frozen)
        self.freeze_b.setText("Unfreeze" if frozen else "Freeze span")
        self.freeze_b.setEnabled(bool(s.anchors()))
        self.canvas.locked = frozen or not lo <= self.index <= hi
        self.frame_label.setText(
            f"Frame {self.index - s.first + 1} / {s.last - s.first + 1}   ·   Span {lo - s.first + 1}–{hi - s.first + 1}"
            + ("   ·   Correction" if self.index in s.anchors() else "")
            + ("   ·   Frozen" if frozen else "")
        )

    def redraw(self, *args):
        self.refresh_controls()
        s = self.session
        lo, hi = s.span()
        frame = s.source.get(self.index)
        if (
            not s.anchors()
            or not lo <= self.index <= hi
            or self.view.currentText() == "Source"
        ):
            self.canvas.frame(frame)
            return
        alpha = finish(s.alpha(self.index), s.data["matte"])
        self.canvas.frame(show_matte(frame, alpha, self.view.currentText()))

    def set_span(self, start):
        s = self.session
        lo, hi = s.span()
        s.data["span"] = [
            min(self.index, hi) if start else lo,
            hi if start else max(self.index, lo),
        ]
        self.redraw()

    def jump(self, i):
        if self.busy:
            return
        s = self.session
        i = max(s.first, min(i, s.last))
        previous = self.index
        self.index = i
        self.slider.blockSignals(True)
        self.slider.setValue(i)
        self.slider.blockSignals(False)
        if (
            s.anchors()
            and s.span()[0] <= i <= s.span()[1]
            and str(i) not in s.data["frames"]
        ):
            # Allow scrubbing a distant uncached frame to be interrupted.
            count = min(abs(i - k) for k in s.anchors())
            if count > 3:
                steps = [0]

                def track(update):
                    def tick():
                        update(steps[0])
                        steps[0] += 1

                    s.state(i, tick)

                if not self.operation("Following subject…", count, track):
                    self.index = previous
                    self.slider.blockSignals(True)
                    self.slider.setValue(previous)
                    self.slider.blockSignals(False)
        try:
            self.redraw()
        except Exception as ex:
            QMessageBox.warning(self, "Roto Brush", str(ex))

    def paint(self, points, radius, negative):
        if self.busy or self.canvas.locked:
            return
        s = self.session
        before = copy.deepcopy(s.data["keys"])
        try:
            s.stroke(
                self.index,
                points,
                radius,
                "edge" if self.edge.isChecked() else "roto",
                negative,
            )
        except Exception as ex:
            QMessageBox.warning(self, "Roto Brush", str(ex))
            return
        self.history = (self.history + [before])[-30:]
        self.redo.clear()
        self.redraw()

    def undo(self, forward):
        if self.busy or self.session.data["frozen"]:
            return
        take, give = (self.redo, self.history) if forward else (self.history, self.redo)
        if not take:
            return
        s = self.session
        give.append(s.data["keys"])
        s.data["keys"] = take.pop()
        s.data["frames"] = {}
        s.cache.clear()
        self.redraw()

    def operation(self, text, count, fn):
        self.busy = True
        dlg = QProgressDialog(text, "Cancel", 0, max(1, count), self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(350)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)

        def update(n):
            dlg.setValue(min(n, count))
            QApplication.processEvents()
            if dlg.wasCanceled():
                raise InterruptedError()

        try:
            fn(update)
            return True
        except InterruptedError:
            return False
        except Exception as ex:
            QMessageBox.warning(self, "Roto Brush", str(ex))
            return False
        finally:
            dlg.close()
            dlg.deleteLater()
            self.busy = False

    def bake(self):
        lo, hi = self.session.span()
        return self.operation("Propagating roto matte…", hi - lo + 1, self.session.bake)

    def freeze(self):
        d = self.session.data
        if d["frozen"]:
            d["frozen"] = False
        elif self.bake():
            d["frozen"] = True
        self.redraw()

    def clear(self):
        if self.busy:
            return
        if (
            QMessageBox.question(
                self, "Remove roto?", "Remove the roto effect from this clip?"
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.result_roto = None
            self.accept()

    def apply(self):
        if self.busy:
            return
        if not self.session.anchors():
            self.reject()
            return
        if self.bake():
            self.result_roto = self.session.data
            self.accept()

    def reject(self):
        if not self.busy:
            super().reject()
