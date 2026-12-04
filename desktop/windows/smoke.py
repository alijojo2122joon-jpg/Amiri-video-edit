"""Execute with the installed runtime to test editing and the packaged encoder on Windows."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


def check(runtime):
    sys.path.insert(0, str(runtime))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase, QImage
    import engine as e
    from editor import Editor, asset_path

    app = QApplication([])
    assert (
        QFontDatabase.addApplicationFont(str(asset_path("Vazirmatn-Regular.ttf"))) >= 0
    )
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        source = td / "تست.mp4"
        target = td / "result.mp4"

        def ff(args):
            subprocess.run(
                [e.FF, "-hide_banner", "-loglevel", "error", "-y", *map(str, args)],
                check=True,
            )

        ff(
            [
                "-f",
                "lavfi",
                "-i",
                "color=red:s=320x180:r=30",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000",
                "-t",
                "2",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                source,
            ]
        )
        win = Editor()
        win.recovery = td / "recovery.amiricut"
        win.show()
        win.add_paths([source])
        win.p["settings"].update(width=320, height=180, fps=30)
        assert len(win.p["assets"]) == 1 and win.p["assets"][0]["hasAudio"]
        win.timer.stop()
        win.pos = e.US
        win.split()
        assert len(win.p["tracks"][2]["clips"]) == 2
        win.history(False)
        assert len(win.p["tracks"][2]["clips"]) == 1
        win.history(True)
        assert len(win.p["tracks"][2]["clips"]) == 2
        title = e.clip("", "Title", e.US, 500000)
        title["text"] = {"text": "امیری کات", "size": 0.22, "color": "#ffffff"}
        win.p["tracks"][0]["clips"].append(title)
        win.path = td / "timeline.amiricut"
        assert win.save()
        win.load(win.path)
        win.timer.stop()
        assert (
            json.loads(Path(win.path).read_text(encoding="utf8"))["tracks"]
            == win.p["tracks"]
        )
        for mode, pos, name in [
            ("still", 100000, "before.png"),
            ("still", 750000, "during.png"),
            ("export", 0, "result.mp4"),
        ]:
            e.render(
                win.p, td / name, mode, pos, threading.Event(), lambda progress: None
            )
        before = QImage(str(td / "before.png"))
        during = QImage(str(td / "during.png"))
        assert (
            before.size() == during.size()
            and before != during
            and before.pixelColor(10, 10).red() > 180
        )
        verification = e.probe(target)
        assert (
            verification["hasAudio"]
            and abs(verification["durationUs"] - 2 * e.US) < 50000
        )
        ff(["-i", target, "-f", "null", "-"])
        win.player.setSource(QUrl.fromLocalFile(str(target)))
        loop = QEventLoop()
        times = []

        def progress(pos):
            if pos > 150:
                times.append(pos)
                loop.quit()

        win.player.positionChanged.connect(progress)
        QTimer.singleShot(20000, loop.quit)
        win.player.play()
        loop.exec()
        win.player.stop()
        assert times, "Qt player did not advance: " + win.player.errorString()
        import runpy

        check_roto = runpy.run_path(str(Path(__file__).with_name("roto_smoke.py")))[
            "check_roto"
        ]
        check_roto(win, td)
        win.dirty = False
        win.close()
        print(
            "PASS: import, split, undo/redo, project persistence, Farsi compositing, H.264/AAC export, Qt playback"
        )


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
