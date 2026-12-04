"""Offline desktop compositor. The timeline uses Amiri Cut's integer-microsecond edit model."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FF = (
    str(ROOT / "ffmpeg.exe")
    if (ROOT / "ffmpeg.exe").exists()
    else (shutil.which("ffmpeg") or "ffmpeg")
)
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
US = 1_000_000
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"}
LANES = (
    ("TEXT", "Titles"),
    ("OVERLAY", "Overlay"),
    ("VIDEO", "Video"),
    ("AUDIO", "Audio"),
)
SIZES = {
    "1080p landscape": (1920, 1080),
    "1080p portrait": (1080, 1920),
    "1080 square": (1080, 1080),
    "720p landscape": (1280, 720),
    "720p portrait": (720, 1280),
    "4K landscape": (3840, 2160),
}


def uid():
    return uuid.uuid4().hex[:16]


def project():
    now = int(time.time() * 1000)
    return dict(
        desktopVersion=1,
        formatVersion=1,
        id=uid(),
        name="Untitled",
        createdAt=now,
        modifiedAt=now,
        settings=dict(
            width=1920,
            height=1080,
            fps=30,
            aspectLabel="16:9",
            resolutionLabel="1080p landscape",
        ),
        tracks=[dict(id=uid(), kind=k, name=n, clips=[]) for k, n in LANES],
        assets=[],
        markers=[],
        playheadUs=0,
    )


def duration(c):
    return round((c["sourceOutUs"] - c["sourceInUs"]) / c.get("speed", 1))


def end(c):
    return c["startUs"] + duration(c)


def length(p):
    return max((end(c) for t in p["tracks"] for c in t["clips"]), default=0)


def clip(a, name, length_us, start):
    return dict(
        id=uid(),
        assetId=a,
        name=name,
        startUs=start,
        sourceInUs=0,
        sourceOutUs=length_us,
        speed=1.0,
        volume=1.0,
    )


def asset_for(p, c):
    return next((a for a in p["assets"] if a["id"] == c["assetId"]), None)


def value(c, key, default):
    return c.get("transform", {}).get("p", {}).get(key, {}).get("v", default)


def set_value(c, key, val):
    c.setdefault("transform", {}).setdefault("p", {})[key] = {"v": val}


def atomic_save(path, p):
    path = Path(path)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as f:
        temp = Path(f.name)
        try:
            json.dump(p, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def probe(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError("File not found: " + str(path))
    # FFmpeg reports container duration and selected streams to stderr.
    info = subprocess.run(
        [FF, "-hide_banner", "-nostdin", "-i", str(path)],
        capture_output=True,
        creationflags=FLAGS,
    ).stderr.decode("utf-8", "replace")
    audio = bool(re.search(r"Stream #.*?: Audio:", info))
    video = any(
        "Video:" in line and "Stream #" in line and "(attached pic)" not in line
        for line in info.splitlines()
    )
    image = video and path.suffix.lower() in PICTURES
    if not audio and not video:
        raise ValueError("Unsupported media: " + path.name)
    match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", info)
    dur = (
        round((int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])) * US)
        if match
        else 0
    )
    if not image and dur <= 0:
        raise ValueError("Cannot read the duration of " + path.name)
    return dict(
        id=uid(),
        uri=str(path),
        type="IMAGE" if image else ("VIDEO" if video else "AUDIO"),
        name=path.name,
        durationUs=0 if image else dur,
        hasAudio=audio,
    )


def run(args, stop):
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            [FF, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
            stdout=subprocess.DEVNULL,
            stderr=log,
            creationflags=FLAGS,
        )
        try:
            while proc.poll() is None:
                if stop.wait(0.06):
                    proc.kill()
                    raise InterruptedError("Cancelled")
            if proc.returncode:
                log.seek(0)
                raise RuntimeError(
                    log.read().decode("utf-8", "replace")[-1500:]
                    or "FFmpeg could not render this media."
                )
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def title_image(c, size, path):
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QImage, QPainter, QColor, QFont

    w, h = size
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    try:
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = QFont("Vazirmatn")
        font.setPixelSize(max(8, round(h * c["text"].get("size", 0.08))))
        painter.setFont(font)
        painter.setPen(QColor(c["text"].get("color", "#ffffff")))
        painter.drawText(
            QRectF(w * 0.04, 0, w * 0.92, h),
            int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap),
            c["text"]["text"],
        )
    finally:
        painter.end()
    if not img.save(str(path)):
        raise RuntimeError("Could not prepare text layer.")


def tempo(speed):
    chain = []
    while speed > 2:
        chain.append("atempo=2")
        speed /= 2
    while speed < 0.5:
        chain.append("atempo=0.5")
        speed *= 2
    return chain + [f"atempo={speed:.8f}"]


def segment(p, size, frame, count, tmp, target, still, stop):
    w, h = size
    fps = p["settings"]["fps"]
    now = frame * US / fps
    sec = count / fps
    args = ["-filter_complex_threads", "2"]
    graph = [f"color=c=black:s={w}x{h}:r={fps}:d={sec + 1:.8f},format=yuv420p[base0]"]
    aud = []
    base = idx = 0
    for track in reversed(p["tracks"]):
        for c in track["clips"]:
            # Round boundaries to the same project frame grid as the segment splitter.
            if not round(c["startUs"] * fps / US) <= frame < round(end(c) * fps / US):
                continue
            a = asset_for(p, c)
            title = c.get("text")
            visual = (title or (a and a["type"] != "AUDIO")) and not track.get("hidden")
            sound = (
                a
                and a["hasAudio"]
                and not still
                and not (track.get("muted") or c.get("muted"))
                and c.get("volume", 1) > 0
            )
            if not visual and not sound:
                continue
            speed = c.get("speed", 1)
            if title:
                path = tmp / (c["id"] + ".png")
                if not path.exists():
                    title_image(c, size, path)
            else:
                path = Path(a["uri"])
                if not path.is_file():
                    raise ValueError("Media file missing: " + a["name"])
            if title or a["type"] == "IMAGE":
                args += ["-loop", "1", "-framerate", str(fps)]
            else:
                source = c["sourceInUs"] + max(0, now - c["startUs"]) * speed
                args += [
                    "-ss",
                    f"{source / US:.8f}",
                    "-t",
                    f"{max(0.15, sec * speed + 0.15):.8f}",
                ]
            args += ["-threads", "2", "-i", str(path)]
            use_matte = bool(visual and c.get("roto", {}).get("frames"))
            if visual:
                zoom = value(c, "scale", 1)
                sw = max(2, round(w * zoom / 2) * 2)
                sh = max(2, round(h * zoom / 2) * 2)
                timed = [
                    f"setpts=(PTS-STARTPTS)/{speed}",
                    f"fps={fps}:start_time=0:round=near",
                ]
                video_in = f"[{idx}:v:0]"
                if use_matte:
                    from roto import write_sequence

                    source_us = c["sourceInUs"] + max(0, now - c["startUs"]) * speed
                    path = tmp / f"matte-{idx}.pngs"
                    write_sequence(
                        c["roto"], source_us, US * speed / fps, count, path, stop
                    )
                    args += [
                        "-f",
                        "image2pipe",
                        "-c:v",
                        "png",
                        "-framerate",
                        str(fps),
                        "-i",
                        str(path),
                    ]
                    graph.append(
                        video_in + ",".join(timed) + f",format=rgba[timed{idx}]"
                    )
                    graph.append(
                        f"[{idx + 1}:v][timed{idx}]scale2ref=w=iw:h=ih[mask{idx}][picture{idx}]"
                    )
                    graph.append(f"[picture{idx}]split[colors{idx}][original{idx}]")
                    graph.append(f"[original{idx}]alphaextract[originalpha{idx}]")
                    graph.append(f"[mask{idx}]format=gray[gray{idx}]")
                    graph.append(
                        f"[originalpha{idx}][gray{idx}]blend=all_mode=multiply[alpha{idx}]"
                    )
                    graph.append(f"[colors{idx}][alpha{idx}]alphamerge[cutout{idx}]")
                    timed = []
                    video_in = f"[cutout{idx}]"
                filters = timed + [
                    f"scale={sw}:{sh}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "setsar=1",
                ]
                if c.get("flipH"):
                    filters.append("hflip")
                if c.get("flipV"):
                    filters.append("vflip")
                if c.get("brightness", 0) or c.get("saturation", 1) != 1:
                    filters.append(
                        f"eq=brightness={c.get('brightness', 0)}:saturation={c.get('saturation', 1)}"
                    )
                filters += [
                    "format=rgba",
                    f"colorchannelmixer=aa={value(c, 'opacity', 1)}",
                ]
                rot = value(c, "rot", 0)
                if rot:
                    filters.append(
                        f"rotate={rot}*PI/180:ow=rotw({rot}*PI/180):oh=roth({rot}*PI/180):c=none"
                    )
                graph.append(video_in + ",".join(filters) + f"[v{idx}]")
                graph.append(
                    f"[base{base}][v{idx}]overlay=x=(W-w)/2+W*{value(c, 'px', 0)}:y=(H-h)/2+H*{value(c, 'py', 0)}:eof_action=repeat[base{base + 1}]"
                )
                base += 1
            if sound:
                filters = [
                    "asetpts=PTS-STARTPTS",
                    *tempo(speed),
                    f"volume={c.get('volume', 1)}",
                    "aresample=48000",
                    "aformat=channel_layouts=stereo",
                ]
                graph.append(f"[{idx}:a:0]" + ",".join(filters) + f"[a{idx}]")
                aud.append(f"[a{idx}]")
            idx += 2 if use_matte else 1
    if not still:
        graph.append(f"anullsrc=r=48000:cl=stereo:d={sec:.8f}[silence]")
        graph.append(
            "[silence]"
            + "".join(aud)
            + f"amix=inputs={len(aud) + 1}:duration=first:normalize=0,atrim=end_sample={round(sec * 48000)}[mix]"
        )
    args += ["-filter_complex", ";".join(graph), "-map", f"[base{base}]"]
    if still:
        args += ["-frames:v", "1", "-threads", "1", str(target)]
    else:
        args += [
            "-map",
            "[mix]",
            "-t",
            f"{sec:.8f}",
            "-c:v",
            "libx264",
            "-threads",
            "3",
            "-preset",
            "veryfast",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            str(target),
        ]
    run(args, stop)


def render(p, output, mode, playhead, stop, progress):
    fps = p["settings"]["fps"]
    w, h = p["settings"]["width"], p["settings"]["height"]
    if mode != "export":
        factor = min(1, 720 / max(w, h))
        w = max(2, round(w * factor / 2) * 2)
        h = max(2, round(h * factor / 2) * 2)
    frames = max(1, round(length(p) * fps / US))
    with tempfile.TemporaryDirectory(prefix="amiri-render-") as temp:
        tmp = Path(temp)
        if mode == "still":
            segment(
                p,
                (w, h),
                max(0, min(frames - 1, round(playhead * fps / US))),
                1,
                tmp,
                output,
                True,
                stop,
            )
            return
        cuts = {0, frames}
        for tr in p["tracks"]:
            for c in tr["clips"]:
                cuts.update([round(c["startUs"] * fps / US), round(end(c) * fps / US)])
        points = sorted(cuts)
        paths = []
        for i, (lo, hi) in enumerate(zip(points, points[1:])):
            part = tmp / f"part-{i}.mkv"
            segment(p, (w, h), lo, hi - lo, tmp, part, False, stop)
            paths.append(part)
            progress(round(95 * hi / frames))
        listing = tmp / "segments.txt"
        listing.write_text(
            "".join(f"file '{s.name}'\n" for s in paths), encoding="utf-8"
        )
        # The final replacement is atomic, also when re-exporting to an existing file.
        fd, stage = tempfile.mkstemp(
            prefix=".amiri-", suffix=".mp4", dir=Path(output).parent
        )
        os.close(fd)
        try:
            run(
                [
                    "-f",
                    "concat",
                    "-safe",
                    "1",
                    "-i",
                    str(listing),
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-movflags",
                    "+faststart",
                    "-t",
                    f"{frames / fps:.8f}",
                    stage,
                ],
                stop,
            )
            os.replace(stage, output)
        finally:
            Path(stage).unlink(missing_ok=True)
        progress(100)
