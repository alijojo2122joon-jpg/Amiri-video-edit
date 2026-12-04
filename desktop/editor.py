import copy
import json
import sys
import tempfile
import threading
from pathlib import Path
from PySide6.QtCore import (
    Qt,
    QRectF,
    QPointF,
    Signal,
    QObject,
    QTimer,
    QUrl,
    QStandardPaths,
)
from PySide6.QtGui import (
    QAction,
    QKeySequence,
    QFontDatabase,
    QPainter,
    QColor,
    QPen,
    QPixmap,
    QIcon,
    QFontMetrics,
)
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFormLayout,
    QDoubleSpinBox,
    QFileDialog,
    QMessageBox,
    QInputDialog,
    QSplitter,
    QScrollArea,
    QStackedWidget,
    QComboBox,
    QLineEdit,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QProgressDialog,
    QSizePolicy,
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget
import engine as e


def clock(us):
    m, s = divmod(max(0, us) / e.US, 60)
    return f"{int(m):02}:{s:05.2f}"


def button(text, slot):
    b = QPushButton(text)
    b.clicked.connect(lambda: slot())
    return b


def label(text):
    w = QLabel(text)
    w.setObjectName("heading")
    return w


def asset_path(name):
    for path in (
        e.ROOT / name,
        e.ROOT.parent / "branding" / name,
        e.ROOT.parent / "app/src/main/assets/fonts" / name,
    ):
        if path.exists():
            return path
    return e.ROOT / name


class Timeline(QWidget):
    picked = Signal(int, str, int)
    moved = Signal(int, str, int)

    def __init__(self):
        super().__init__()
        self.p = e.project()
        self.pos = 0
        self.sel = ""
        self.lane = 2
        self.zoom = 85
        self.left = 86
        self.row = 36
        self.top = 25
        self.drag = None

    def update_size(self):
        self.setMinimumSize(
            max(600, self.left + round((e.length(self.p) / e.US + 2) * self.zoom)),
            self.top + len(self.p["tracks"]) * self.row + 3,
        )
        self.update()

    def paintEvent(self, ev):
        q = QPainter(self)
        q.fillRect(self.rect(), QColor("#111114"))
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = {
            "TEXT": "#835f20",
            "OVERLAY": "#36589f",
            "VIDEO": "#443775",
            "AUDIO": "#14655f",
        }
        sec = 1 if self.zoom >= 70 else 2 if self.zoom >= 35 else 5
        for i in range(0, int((self.width() - self.left) / self.zoom) + 1, sec):
            x = self.left + i * self.zoom
            if x + 45 < ev.rect().left() or x > ev.rect().right():
                continue
            q.setPen(QColor("#39393f"))
            q.drawLine(int(x), 18, int(x), self.height())
            q.setPen(QColor("#aaaab3"))
            q.drawText(int(x) + 4, 16, clock(i * e.US)[:-3])
        for j, tr in enumerate(self.p["tracks"]):
            y = self.top + j * self.row
            q.fillRect(
                0,
                y,
                self.left - 3,
                self.row - 1,
                QColor("#32294f" if j == self.lane else "#202024"),
            )
            q.setPen(QColor("#eeeeef"))
            q.drawText(9, y + 23, tr["name"])
            q.setPen(QColor("#28282c"))
            q.drawLine(0, y + self.row - 1, self.width(), y + self.row - 1)
            for c in tr["clips"]:
                x = self.left + c["startUs"] / e.US * self.zoom
                w = max(2, e.duration(c) / e.US * self.zoom)
                rect = QRectF(x, y + 3, w, self.row - 6)
                q.setPen(
                    QPen(
                        QColor("#d5c8ff" if c["id"] == self.sel else "#595462"),
                        2 if c["id"] == self.sel else 1,
                    )
                )
                q.setBrush(QColor(colors[tr["kind"]]))
                q.drawRoundedRect(rect, 4, 4)
                q.save()
                q.setClipRect(rect)
                q.setPen(Qt.GlobalColor.white)
                q.drawText(
                    QPointF(x + 7, y + 23),
                    QFontMetrics(q.font()).elidedText(
                        c["name"], Qt.TextElideMode.ElideRight, max(0, int(w) - 13)
                    ),
                )
                q.restore()
        x = self.left + int(self.pos / e.US * self.zoom)
        q.setPen(QPen(QColor("#ffba64"), 2))
        q.drawLine(x, 0, x, self.height())
        q.end()

    def point(self, event):
        pt = event.position()
        j = max(0, min(len(self.p["tracks"]) - 1, int((pt.y() - self.top) // self.row)))
        t = max(
            0,
            round((pt.x() - self.left) / self.zoom * self.p["settings"]["fps"])
            * e.US
            / self.p["settings"]["fps"],
        )
        return j, int(t)

    def mousePressEvent(self, event):
        j, t = self.point(event)
        x = event.position().x()
        if event.position().y() < self.top:
            self.picked.emit(self.lane, self.sel, t)
            return
        c = (
            next(
                (
                    c
                    for c in self.p["tracks"][j]["clips"]
                    if c["startUs"] <= t < e.end(c)
                ),
                None,
            )
            if x >= self.left
            else None
        )
        self.drag = (j, c["id"], x, c["startUs"]) if c else None
        self.picked.emit(j, c["id"] if c else "", t if x >= self.left else self.pos)

    def mouseReleaseEvent(self, event):
        if self.drag:
            lane, ident, startx, start = self.drag
            self.drag = None
            dx = event.position().x() - startx
            if abs(dx) >= 6:
                pos = max(
                    0,
                    round((start / e.US + dx / self.zoom) * self.p["settings"]["fps"])
                    * e.US
                    / self.p["settings"]["fps"],
                )
                self.moved.emit(lane, ident, round(pos))


class Jobs(QObject):
    done = Signal(int, str, str, str)
    progress = Signal(int, int)


class Editor(QMainWindow):
    def __init__(self):
        super().__init__()
        self.p = e.project()
        self.path = None
        self.dirty = False
        self.prev = []
        self.future = []
        self.local = tempfile.TemporaryDirectory(prefix="amiri-edit-")
        self.recovery = (
            Path(
                QStandardPaths.writableLocation(
                    QStandardPaths.StandardLocation.AppLocalDataLocation
                )
            )
            / "recovery.amiricut"
        )
        self.recovery.parent.mkdir(parents=True, exist_ok=True)
        self.pos = 0
        self.lane = 2
        self.sel = ""
        self.serial = 0
        self.active = None
        self.progressBox = None
        self.proxy = None
        self.workers = []
        self.closing = False
        self.jobs = Jobs()
        self.jobs.done.connect(self.finished)
        self.jobs.progress.connect(self.progress)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.positionChanged.connect(self.play_position)
        self.player.playbackStateChanged.connect(self.play_state)
        self.player.errorOccurred.connect(
            lambda error, msg: self.statusBar().showMessage(msg)
        )
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.still)
        self.setWindowIcon(QIcon(str(asset_path("amiri-cut-logo.png"))))
        self.resize(1170, 785)
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(8)
        self.setCentralWidget(root)
        top = QHBoxLayout()
        lay.addLayout(top)
        mark = QLabel()
        mark.setPixmap(
            QPixmap(str(asset_path("amiri-cut-logo.png"))).scaled(
                36,
                36,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        top.addWidget(mark)
        brand = QLabel("Amiri Cut")
        brand.setObjectName("brand")
        top.addWidget(brand)
        top.addStretch()
        for title, fn in [
            ("Import media", self.import_media),
            ("Add text", self.add_text),
            ("Export MP4", self.export),
        ]:
            b = button(title, fn)
            top.addWidget(b)
            if fn == self.export:
                b.setObjectName("primary")
        upper = QSplitter()
        lay.addWidget(upper, 1)
        monitor = QWidget()
        ml = QVBoxLayout(monitor)
        ml.setContentsMargins(0, 0, 3, 0)
        ml.addWidget(label("PREVIEW"))
        self.stack = QStackedWidget()
        self.stillview = QLabel("Import a video, image or audio file to begin.")
        self.stillview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stillview.setStyleSheet("background:#09090b;color:#a1a1aa")
        self.stillview.setMinimumSize(290, 155)
        self.stillview.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )
        self.stack.addWidget(self.stillview)
        self.video = QVideoWidget()
        self.stack.addWidget(self.video)
        self.player.setVideoOutput(self.video)
        ml.addWidget(self.stack, 1)
        transport = QHBoxLayout()
        ml.addLayout(transport)
        transport.addWidget(
            button(
                "◀ Frame",
                lambda: self.seek(self.pos - round(e.US / self.p["settings"]["fps"])),
            )
        )
        self.playButton = button("Play", self.play)
        transport.addWidget(self.playButton)
        transport.addWidget(
            button(
                "Frame ▶",
                lambda: self.seek(self.pos + round(e.US / self.p["settings"]["fps"])),
            )
        )
        self.timeLabel = QLabel()
        transport.addStretch()
        transport.addWidget(self.timeLabel)
        upper.addWidget(monitor)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setMinimumWidth(245)
        sc.setMaximumWidth(370)
        upper.addWidget(sc)
        side = QWidget()
        sc.setWidget(side)
        form = QFormLayout(side)
        form.addRow(label("CLIP INSPECTOR"))
        self.clipname = QLabel("Select a clip")
        self.clipname.setWordWrap(True)
        form.addRow(self.clipname)
        self.roto_b = button("Roto Brush & Refine Edge…", self.edit_roto)
        form.addRow(self.roto_b)
        self.fields = {}
        for key, name, low, hi, step in [
            ("startUs", "Timeline start · s", 0, 86400, 0.1),
            ("sourceInUs", "Source in · s", 0, 86400, 0.1),
            ("sourceOutUs", "Source out · s", 0.001, 86400, 0.1),
            ("speed", "Speed ×", 0.25, 4, 0.25),
            ("volume", "Volume ×", 0, 2, 0.1),
            ("scale", "Scale ×", 0.05, 5, 0.05),
            ("px", "Position X", -1.5, 1.5, 0.05),
            ("py", "Position Y", -1.5, 1.5, 0.05),
            ("rot", "Rotation °", -360, 360, 5),
            ("opacity", "Opacity", 0, 1, 0.05),
            ("brightness", "Brightness", -1, 1, 0.05),
            ("saturation", "Saturation", 0, 3, 0.1),
        ]:
            w = QDoubleSpinBox()
            w.setDecimals(3 if key.endswith("Us") else 2)
            w.setRange(low, hi)
            w.setSingleStep(step)
            form.addRow(name, w)
            self.fields[key] = w
        form.addRow(button("Apply clip changes", self.apply))
        form.addRow(button("Edit title…", self.edit_title))
        upper.setStretchFactor(0, 5)
        ot = QHBoxLayout()
        lay.addLayout(ot)
        ot.addWidget(label("TIMELINE"))
        ot.addStretch()
        for title, fn in [
            ("Split", self.split),
            ("Duplicate", self.duplicate),
            ("Delete", self.remove),
            ("Add track", self.add_track),
            ("−", lambda: self.zoom(0.75)),
            ("+", lambda: self.zoom(1.33)),
        ]:
            ot.addWidget(button(title, fn))
        self.timeline = Timeline()
        self.timeline.picked.connect(self.pick)
        self.timeline.moved.connect(self.move)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.timeline)
        self.scroll.setMinimumHeight(155)
        self.scroll.setMaximumHeight(248)
        lay.addWidget(self.scroll)
        for menu, items in [
            (
                "File",
                [
                    ("New project", "Ctrl+N", self.new),
                    ("Open project…", "Ctrl+O", self.open),
                    ("Save project", "Ctrl+S", self.save),
                    ("Save as…", "Ctrl+Shift+S", lambda: self.save(True)),
                    ("Import media…", "Ctrl+I", self.import_media),
                    ("Project settings…", "", self.settings),
                    ("Export MP4…", "Ctrl+E", self.export),
                ],
            ),
            (
                "Edit",
                [
                    ("Undo", "Ctrl+Z", lambda: self.history(False)),
                    ("Redo", "Ctrl+Shift+Z", lambda: self.history(True)),
                    ("Split at playhead", "Ctrl+K", self.split),
                    ("Duplicate clip", "Ctrl+D", self.duplicate),
                    ("Delete clip", "Delete", self.remove),
                ],
            ),
            ("Playback", [("Play / pause", "Space", self.play)]),
        ]:
            m = self.menuBar().addMenu(menu)
            for title, shortcut, fn in items:
                a = QAction(title, self)
                a.triggered.connect(lambda checked=False, fn=fn: fn())
                if shortcut:
                    a.setShortcut(QKeySequence(shortcut))
                m.addAction(a)
        self.setAcceptDrops(True)
        self.refresh()

    def warn(self, msg):
        QMessageBox.warning(self, "Amiri Cut", str(msg))

    def current(self):
        return next(
            (c for c in self.p["tracks"][self.lane]["clips"] if c["id"] == self.sel),
            None,
        )

    def snapshot(self):
        return copy.deepcopy(self.p)

    def commit(self, before):
        self.prev = (self.prev + [before])[-45:]
        self.future = []
        self.changed()

    def changed(self):
        self.dirty = True
        self.proxy = None
        self.stop()
        self.refresh()
        try:
            e.atomic_save(self.recovery, self.p)
        except OSError as ex:
            self.statusBar().showMessage(str(ex))

    def history(self, forward):
        take, give = (self.future, self.prev) if forward else (self.prev, self.future)
        if take:
            give.append(self.snapshot())
            self.p = take.pop()
            self.lane = min(self.lane, len(self.p["tracks"]) - 1)
            self.changed()

    def refresh(self):
        self.pos = min(self.pos, e.length(self.p))
        self.setWindowTitle(
            self.p["name"] + (" *" if self.dirty else "") + "  —  Amiri Cut"
        )
        c = self.current()
        self.clipname.setText(c["name"] if c else "Select a clip")
        asset = e.asset_for(self.p, c) if c else None
        self.roto_b.setEnabled(bool(asset and asset["type"] in ("VIDEO", "IMAGE")))
        for key, w in self.fields.items():
            w.setEnabled(bool(c))
            if c:
                val = (
                    c[key] / e.US
                    if key.endswith("Us")
                    else e.value(
                        c,
                        key,
                        {
                            "scale": 1,
                            "opacity": 1,
                            "saturation": 1,
                            "speed": 1,
                            "volume": 1,
                        }.get(key, 0),
                    )
                    if key not in c
                    else c[key]
                )
                w.setValue(val)
        self.timeline.p = self.p
        self.timeline.lane = self.lane
        self.timeline.sel = self.sel
        self.timeline.update_size()
        self.time()
        if e.length(self.p):
            self.timer.start()
        else:
            self.stillview.setPixmap(QPixmap())
            self.stillview.setText("Import a video, image or audio file to begin.")
            self.stack.setCurrentIndex(0)

    def time(self):
        self.timeline.pos = self.pos
        self.timeline.update()
        self.timeLabel.setText(clock(self.pos) + "  /  " + clock(e.length(self.p)))

    def pick(self, lane, ident, pos):
        self.lane = lane
        self.sel = ident
        self.seek(pos)
        self.refresh()

    def seek(self, pos):
        self.pos = max(0, min(e.length(self.p), pos))
        self.time()
        if self.proxy and self.stack.currentIndex() == 1:
            self.player.setPosition(round(self.pos / 1000))
        else:
            self.timer.start()

    def zoom(self, n):
        self.timeline.zoom = min(360, max(10, self.timeline.zoom * n))
        self.timeline.update_size()

    def stop(self):
        self.timer.stop()
        self.player.stop()
        self.player.setSource(QUrl())
        self.stack.setCurrentIndex(0)
        if self.active:
            self.active[1].set()
            self.active = None
        self.serial += 1

    def works(self, mode, path):
        self.timer.stop()
        if self.active:
            self.active[1].set()
        self.serial += 1
        ident = self.serial
        stop = threading.Event()
        self.active = (mode, stop)
        p = self.snapshot()
        pos = self.pos
        if mode != "still":
            d = QProgressDialog(
                "Rendering preview…" if mode == "preview" else "Exporting MP4…",
                "Cancel",
                0,
                100,
                self,
            )
            d.setWindowModality(Qt.WindowModality.WindowModal)
            d.setAutoClose(False)
            d.setAutoReset(False)
            d.setMinimumDuration(0)
            d.setValue(0)
            d.canceled.connect(stop.set)
            self.progressBox = d

        def work():
            try:
                e.render(
                    p,
                    path,
                    mode,
                    pos,
                    stop,
                    lambda v: self.jobs.progress.emit(ident, v),
                )
                err = ""
            except InterruptedError:
                err = "Cancelled"
            except Exception as ex:
                err = str(ex)
            self.jobs.done.emit(ident, mode, str(path), err)

        self.workers = [w for w in self.workers if w.is_alive()]
        w = threading.Thread(target=work, daemon=True)
        self.workers.append(w)
        w.start()

    def progress(self, i, n):
        if i == self.serial and self.progressBox:
            self.progressBox.setValue(n)

    def still(self):
        if (
            self.closing
            or not e.length(self.p)
            or self.player.isPlaying()
            or self.active
            and self.active[0] != "still"
        ):
            return
        if self.proxy and self.stack.currentIndex() == 1:
            return
        self.works("still", Path(self.local.name) / f"frame-{self.serial + 1}.png")

    def finished(self, i, mode, path, err):
        if mode == "still":
            pix = (
                QPixmap(path)
                if not err and i == self.serial and not self.closing
                else None
            )
            Path(path).unlink(missing_ok=True)
        if i != self.serial or self.closing:
            return
        self.active = None
        if self.progressBox:
            self.progressBox.close()
            self.progressBox.deleteLater()
            self.progressBox = None
        if err:
            self.statusBar().showMessage(err)
            if mode != "still" and err != "Cancelled":
                self.warn(err)
            return
        if mode == "still":
            if pix and not pix.isNull():
                self.lastpix = pix
                self.fit()
                self.stack.setCurrentIndex(0)
        elif mode == "preview":
            self.proxy = path
            self.start_playback()
        else:
            self.statusBar().showMessage("Exported  " + path)
            QMessageBox.information(self, "Export complete", path)

    def fit(self):
        if getattr(self, "lastpix", None):
            self.stillview.setPixmap(
                self.lastpix.scaled(
                    self.stillview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        QTimer.singleShot(0, self.fit)

    def start_playback(self):
        seek = round(self.pos / 1000) if self.pos < e.length(self.p) - 20000 else 0
        self.stack.setCurrentIndex(1)
        url = QUrl.fromLocalFile(self.proxy)
        if self.player.source() != url:
            self.player.setSource(url)
        self.player.setPosition(seek)
        self.player.play()

    def play(self):
        if self.player.isPlaying():
            self.player.pause()
            return
        if not e.length(self.p):
            return
        if self.proxy:
            self.start_playback()
        else:
            self.works(
                "preview", Path(self.local.name) / f"preview-{self.serial + 1}.mp4"
            )

    def play_position(self, ms):
        if self.stack.currentIndex() == 1 and self.player.isPlaying():
            self.pos = ms * 1000
            self.time()

    def play_state(self, state):
        self.playButton.setText("Pause" if self.player.isPlaying() else "Play")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and all(
            u.isLocalFile() for u in event.mimeData().urls()
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_paths([u.toLocalFile() for u in event.mimeData().urls()])

    def import_media(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Import video, image or audio")
        self.add_paths(files)

    def add_paths(self, files):
        before = self.snapshot()
        last = None
        errors = []
        for path in files:
            try:
                a = e.probe(path)
            except Exception as ex:
                errors.append(str(ex))
                continue
            want = "AUDIO" if a["type"] == "AUDIO" else "VIDEO"
            tr = self.p["tracks"][self.lane]
            if tr["kind"] != want and not (want == "VIDEO" and tr["kind"] == "OVERLAY"):
                self.lane = next(
                    i for i, t in enumerate(self.p["tracks"]) if t["kind"] == want
                )
                tr = self.p["tracks"][self.lane]
            start = max(
                (e.end(c) for c in tr["clips"]),
                default=(self.pos if tr["kind"] != "VIDEO" else 0),
            )
            c = e.clip(a["id"], a["name"], a["durationUs"] or 3 * e.US, start)
            tr["clips"].append(c)
            self.p["assets"].append(a)
            last = c
        if last:
            self.sel = last["id"]
            self.pos = last["startUs"]
            self.commit(before)
        if errors:
            self.warn("\n".join(errors))

    def title_dialog(self, text, size, color):
        d = QDialog(self)
        d.setWindowTitle("Title")
        f = QFormLayout(d)
        line = QLineEdit(text)
        line.setMinimumWidth(290)
        f.addRow("Text", line)
        font = QDoubleSpinBox()
        font.setRange(1, 50)
        font.setValue(size * 100)
        f.addRow("Size · % of frame", font)
        tone = [color]
        col = QPushButton(color)

        def choose():
            picked = QColorDialog.getColor(QColor(tone[0]), d)
            if picked.isValid():
                tone[0] = picked.name()
                col.setText(tone[0])

        col.clicked.connect(choose)
        f.addRow("Color", col)
        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec() and line.text().strip():
            return dict(text=line.text(), size=font.value() / 100, color=tone[0])

    def add_text(self):
        spec = self.title_dialog("", 0.08, "#ffffff")
        if not spec:
            return
        before = self.snapshot()
        self.lane = next(
            i for i, t in enumerate(self.p["tracks"]) if t["kind"] == "TEXT"
        )
        tr = self.p["tracks"][self.lane]
        start = self.pos
        for old in sorted(tr["clips"], key=lambda x: x["startUs"]):
            if start < e.end(old) and start + 3 * e.US > old["startUs"]:
                start = e.end(old)
        c = e.clip("", spec["text"], 3 * e.US, start)
        c["text"] = spec
        tr["clips"].append(c)
        self.sel = c["id"]
        self.pos = start
        self.commit(before)

    def edit_roto(self):
        c = self.current()
        asset = e.asset_for(self.p, c) if c else None
        if not asset or asset["type"] not in ("VIDEO", "IMAGE"):
            return
        self.stop()
        try:
            from roto_panel import RotoPanel

            source = c["sourceInUs"] + max(0, self.pos - c["startUs"]) * c.get(
                "speed", 1
            )
            panel = RotoPanel(self, asset, c, self.p["settings"]["fps"], source)
            if panel.exec() and panel.result_roto != c.get("roto"):
                before = self.snapshot()
                if panel.result_roto is None:
                    c.pop("roto", None)
                else:
                    c["roto"] = panel.result_roto
                self.commit(before)
        except Exception as ex:
            self.warn(ex)
        self.refresh()

    def edit_title(self):
        c = self.current()
        if not c or not c.get("text"):
            return
        s = c["text"]
        new = self.title_dialog(s["text"], s["size"], s["color"])
        if new:
            before = self.snapshot()
            c["text"] = new
            c["name"] = new["text"]
            self.commit(before)

    def collides(self, c):
        return any(
            o["id"] != c["id"]
            and o["startUs"] < e.end(c) - 2
            and e.end(o) > c["startUs"] + 2
            for o in self.p["tracks"][self.lane]["clips"]
        )

    def move(self, lane, ident, pos):
        self.lane = lane
        self.sel = ident
        c = self.current()
        edited = {**c, "startUs": pos}
        if self.collides(edited):
            self.statusBar().showMessage(
                "Move would overlap another clip on this track."
            )
            return
        before = self.snapshot()
        c.update(edited)
        self.pos = pos
        self.commit(before)

    def apply(self):
        c = self.current()
        if not c:
            return
        edit = copy.deepcopy(c)
        for k, w in self.fields.items():
            v = w.value()
            if k.endswith("Us"):
                edit[k] = int(round(v * e.US))
            elif k in ("px", "py", "scale", "opacity", "rot"):
                e.set_value(edit, k, v)
            else:
                edit[k] = v
        a = e.asset_for(self.p, c)
        if (
            edit["sourceOutUs"] <= edit["sourceInUs"]
            or e.duration(edit) < e.US / self.p["settings"]["fps"] - 1
            or (a and a["durationUs"] and edit["sourceOutUs"] > a["durationUs"] + 500)
        ):
            return self.warn("Use a valid source range of at least one project frame.")
        if self.collides(edit):
            return self.warn(
                "This edit overlaps the next clip. Move it or use another track."
            )
        before = self.snapshot()
        c.update(edit)
        self.commit(before)

    def split(self):
        c = self.current()
        if not c:
            return
        margin = round(e.US / self.p["settings"]["fps"])
        if min(self.pos - c["startUs"], e.end(c) - self.pos) < margin - 1:
            return self.statusBar().showMessage(
                "Place the playhead inside the selected clip."
            )
        before = self.snapshot()
        new = copy.deepcopy(c)
        cut = c["sourceInUs"] + round((self.pos - c["startUs"]) * c["speed"])
        new.update(id=e.uid(), startUs=self.pos, sourceInUs=cut)
        c["sourceOutUs"] = cut
        self.p["tracks"][self.lane]["clips"].append(new)
        self.sel = new["id"]
        self.commit(before)

    def duplicate(self):
        c = self.current()
        if c:
            before = self.snapshot()
            clips = self.p["tracks"][self.lane]["clips"]
            new = copy.deepcopy(c)
            new.update(id=e.uid(), startUs=max(e.end(x) for x in clips))
            clips.append(new)
            self.sel = new["id"]
            self.pos = new["startUs"]
            self.commit(before)

    def remove(self):
        c = self.current()
        if c:
            before = self.snapshot()
            self.p["tracks"][self.lane]["clips"].remove(c)
            self.sel = ""
            self.commit(before)

    def add_track(self):
        kind, ok = QInputDialog.getItem(
            self,
            "Add track",
            "Track type",
            ["OVERLAY", "AUDIO", "VIDEO", "TEXT"],
            0,
            False,
        )
        if ok:
            before = self.snapshot()
            self.p["tracks"].insert(
                0,
                dict(
                    id=e.uid(),
                    kind=kind,
                    name=kind.title()
                    + " "
                    + str(sum(t["kind"] == kind for t in self.p["tracks"]) + 1),
                    clips=[],
                ),
            )
            self.lane = 0
            self.sel = ""
            self.commit(before)

    def settings(self):
        d = QDialog(self)
        d.setWindowTitle("Project settings")
        form = QFormLayout(d)
        s = self.p["settings"]
        name = QLineEdit(self.p["name"])
        form.addRow("Project name", name)
        wh = QComboBox()
        wh.addItems(list(e.SIZES))
        wh.setCurrentText(s["resolutionLabel"])
        form.addRow("Canvas", wh)
        fps = QComboBox()
        fps.addItems(["24", "25", "30", "50", "60"])
        fps.setCurrentText(str(s["fps"]))
        form.addRow("Frames per second", fps)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        form.addRow(buttons)
        if d.exec():
            before = self.snapshot()
            w, h = e.SIZES[wh.currentText()]
            self.p["name"] = name.text().strip() or "Untitled"
            s.update(
                width=w,
                height=h,
                fps=int(fps.currentText()),
                resolutionLabel=wh.currentText(),
                aspectLabel="16:9" if w > h else "9:16" if w < h else "1:1",
            )
            self.commit(before)

    def allow_close(self):
        if not self.dirty:
            return True
        b = QMessageBox.StandardButton
        ans = QMessageBox.question(
            self,
            "Save project?",
            "Save changes to " + self.p["name"] + "?",
            b.Save | b.Discard | b.Cancel,
            b.Save,
        )
        return ans == b.Discard or (ans == b.Save and self.save())

    def save(self, save_as=False):
        path = self.path
        if not path or save_as:
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Save project",
                str(path or self.p["name"] + ".amiricut"),
                "Amiri Cut project (*.amiricut)",
            )
        if not path:
            return False
        try:
            e.atomic_save(path, self.p)
        except OSError as ex:
            self.warn(ex)
            return False
        self.path = path
        self.dirty = False
        self.recovery.unlink(missing_ok=True)
        self.refresh()
        self.statusBar().showMessage("Saved  " + str(path))
        return True

    def load(self, path, recover=False):
        try:
            p = json.loads(Path(path).read_text(encoding="utf-8"))
            if (
                p.get("desktopVersion") != 1
                or not p["tracks"]
                or not all(k in p["settings"] for k in ("width", "height", "fps"))
            ):
                raise ValueError("Choose an Amiri Cut desktop project.")
            for a in p["assets"]:
                if not Path(a["uri"]).is_file():
                    replacement, _ = QFileDialog.getOpenFileName(
                        self, "Locate missing media — " + a["name"]
                    )
                    if not replacement:
                        return
                    a["uri"] = replacement
        except Exception as ex:
            self.warn(ex)
            return
        self.reset(p, None if recover else path)
        self.dirty = recover
        self.refresh()

    def reset(self, p, path):
        self.stop()
        self.p = p
        self.path = path
        self.dirty = False
        self.prev = []
        self.future = []
        self.sel = ""
        self.proxy = None
        self.pos = 0
        self.lane = next(
            (i for i, t in enumerate(p["tracks"]) if t["kind"] == "VIDEO"), 0
        )
        self.refresh()

    def open(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open project", "", "Amiri Cut project (*.amiricut)"
        )
        if path and self.allow_close():
            self.load(path)

    def new(self):
        if self.allow_close():
            self.reset(e.project(), None)
            self.recovery.unlink(missing_ok=True)
            self.settings()

    def export(self):
        if not e.length(self.p):
            return self.warn("Import media or add a title first.")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export timeline", self.p["name"] + ".mp4", "MP4 video (*.mp4)"
        )
        if path:
            if any(
                Path(a["uri"]).resolve() == Path(path).resolve()
                for a in self.p["assets"]
            ):
                return self.warn("Choose a different filename from your source media.")
            self.player.pause()
            self.works("export", path)

    def closeEvent(self, ev):
        if not self.allow_close():
            ev.ignore()
            return
        self.closing = True
        self.stop()
        for w in self.workers:
            w.join()
        self.local.cleanup()
        self.recovery.unlink(missing_ok=True)
        ev.accept()


STYLE = """
QMainWindow,QWidget { background:#111114; color:#f5f5f7; font-family:'Segoe UI',sans-serif; font-size:13px }
QMenuBar,QMenu,QStatusBar {background:#18181c} QMenu::item:selected {background:#493a78}
QPushButton,QComboBox,QDoubleSpinBox,QLineEdit {background:#242429; border:1px solid #44444b; border-radius:5px; padding:5px 8px}
QPushButton:hover {background:#36333f} QPushButton#primary {background:#7252dc; border-color:#9475ff; font-weight:600}
QLabel#brand {font-size:24px;font-weight:700} QLabel#heading {color:#b9adf2;font-size:11px;font-weight:700}
QScrollArea {border:1px solid #303036} QSplitter::handle {background:#222226} QDoubleSpinBox:disabled {color:#777780}
"""


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Amiri Cut")
    app.setOrganizationName("Amiri")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    QFontDatabase.addApplicationFont(str(asset_path("Vazirmatn-Regular.ttf")))
    win = Editor()
    win.show()
    if win.recovery.exists():
        if (
            QMessageBox.question(
                win, "Recover project?", "Reopen your last unsaved timeline?"
            )
            == QMessageBox.StandardButton.Yes
        ):
            win.load(win.recovery, True)
        else:
            win.recovery.unlink(missing_ok=True)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
