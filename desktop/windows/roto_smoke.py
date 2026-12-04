"""Exercise the actual layer panel, frame propagation, persistence and final compositing."""

import json
import subprocess
import threading
from pathlib import Path


def check_roto(win, tmp):
    import numpy as np
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QPointF
    import engine as e
    from roto import decoded
    from roto_panel import RotoPanel

    tmp = Path(tmp)
    src = tmp / "moving.mp4"
    width, height = 192, 108
    fps = 12
    yy, xx = np.mgrid[:height, :width]
    src_frames = []
    for i in range(fps):
        # A moving antialiased subject with a soft fringe and a second distractor.
        alpha = np.clip((22 - np.hypot(xx - (60 + i * 3), yy - 54)) / 3, 0, 1)
        bg = np.empty((height, width, 3), np.uint8)
        bg[:] = [155, 56, 30]
        bg[12:22, 120:132] = [12, 221, 80]
        col = np.array([40, 220, 60])
        src_frames.append(
            np.uint8(bg * (1 - alpha[:, :, None]) + col * alpha[:, :, None])
        )
    subprocess.run(
        [
            e.FF,
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ],
        input=b"".join(v.tobytes() for v in src_frames),
        check=True,
    )
    win.reset(e.project(), None)
    win.p["settings"].update(width=width, height=height, fps=fps)
    win.add_paths([src])
    win.timer.stop()
    assert win.roto_b.isEnabled()
    clip = win.current()
    asset = e.asset_for(win.p, clip)
    panel = RotoPanel(win, asset, clip, fps, 5 * e.US / fps)
    panel.show()
    QApplication.processEvents()

    def stroke(points, alt=False):
        mods = (
            Qt.KeyboardModifier.AltModifier if alt else Qt.KeyboardModifier.NoModifier
        )
        for n, p in enumerate(points):
            down = n == 0
            up = n == len(points) - 1
            pos = QPointF(panel.canvas.mapFromScene(QPointF(*p)))
            typ = (
                QEvent.Type.MouseButtonPress
                if down
                else QEvent.Type.MouseButtonRelease
                if up
                else QEvent.Type.MouseMove
            )
            btn = Qt.MouseButton.LeftButton
            event = QMouseEvent(
                typ,
                pos,
                pos,
                pos,
                btn if down or up else Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton if up else btn,
                mods,
            )
            QApplication.sendEvent(panel.canvas.viewport(), event)

    panel.brush.setValue(8)
    stroke([(72, 53), (75, 54), (79, 55)])
    first = panel.session.alpha(5)
    assert first[54, 75] > 245 and first[5, 5] < 10 and first[16, 126] < 10
    stroke([(88, 63), (89, 64)], True)
    assert panel.session.alpha(5)[63, 88] < 5
    panel.undo(False)
    panel.undo(True)
    assert panel.session.alpha(5)[63, 88] < 5
    panel.undo(False)
    panel.edge.click()
    panel.brush.setValue(12)
    stroke([(92, 43), (95, 53), (93, 61)])
    edge = panel.session.alpha(5)
    assert np.count_nonzero((edge > 10) & (edge < 245)) > 10
    panel.jump(9)
    panel.rb.click()
    panel.brush.setValue(5)
    stroke([(86, 53), (87, 54)])
    panel.freeze()
    assert panel.session.data["frozen"] and panel.canvas.locked
    assert len(panel.session.data["frames"]) == fps
    for i in (0, 5, 9, 11):
        mask = decoded(panel.session.data["frames"][str(i)])
        x = 60 + i * 3
        assert mask[54, x] > 245 and mask[2, 2] < 5 and mask[54, x + 29] < 10
        truth = (xx - x) ** 2 + (yy - 54) ** 2 < 21**2
        assert (
            np.count_nonzero(truth & (mask > 127))
            / np.count_nonzero(truth | (mask > 127))
            > 0.84
        )
    panel.feather.setValue(0.5)
    panel.apply()
    clip["roto"] = panel.result_roto
    assert clip["roto"]["frozen"]
    saved = tmp / "roto.amiricut"
    e.atomic_save(saved, win.p)
    project = json.loads(saved.read_text(encoding="utf-8"))
    seen = []
    for mode, name in [("still", "cut.png"), ("export", "cut.mp4")]:
        e.render(
            project,
            tmp / name,
            mode,
            round(5 * e.US / fps),
            threading.Event(),
            seen.append,
        )
    from PySide6.QtGui import QImage

    def pixels(img):
        assert img.pixelColor(5, 5).blue() < 15 and img.pixelColor(75, 54).green() > 145

    pixels(QImage(str(tmp / "cut.png")))
    raw = subprocess.check_output(
        [
            e.FF,
            "-v",
            "error",
            "-i",
            str(tmp / "cut.mp4"),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ]
    )
    rendered = np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)
    assert (
        len(rendered) == fps
        and rendered[-1, 6, 6].max() < 17
        and rendered[-1, 54, 93, 1] > 145
    )
    # Saved correction remains editable after reopening and a split preserves source-space timing.
    win.load(saved)
    win.timer.stop()
    win.lane = 2
    win.sel = win.p["tracks"][2]["clips"][0]["id"]
    win.pos = e.US // 2
    win.split()
    split = win.current()
    assert split["sourceInUs"] == e.US // 2
    reopened = RotoPanel(win, asset, split, fps, split["sourceInUs"])
    assert reopened.canvas.locked
    reopened.freeze()
    assert not reopened.canvas.locked
    reopened.reject()
    panel.close()
    print(
        "PASS: Roto/Refine Edge mouse strokes, Alt subtraction, undo, correction, partial alpha, motion in both directions, Freeze, split, save/reopen, composited preview and MP4 export"
    )
