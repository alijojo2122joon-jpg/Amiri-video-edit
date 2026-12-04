"""Stroke-guided foreground selection, edge matting, and bidirectional propagation."""

import base64
import copy
import math
import struct
import subprocess
from collections import OrderedDict

import cv2
import numpy as np
import engine as e

# Avoid competing with the compositor for all CPU cores on a laptop.
cv2.setNumThreads(2)
DEFAULT_MATTE = {"feather": 0.0, "shift": 0, "contrast": 100, "invert": False}


def encoded(mask):
    ok, buf = cv2.imencode(".png", mask, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise ValueError("Could not encode the roto matte.")
    return base64.b64encode(buf).decode("ascii")


def decoded(s):
    out = cv2.imdecode(
        np.frombuffer(base64.b64decode(s), np.uint8), cv2.IMREAD_GRAYSCALE
    )
    if out is None:
        raise ValueError("Could not read the saved roto matte.")
    return out


def kernel(radius):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)


def brush(shape, points, radius):
    mark = np.zeros(shape, np.uint8)
    pts = np.asarray(points, np.int32)
    cv2.polylines(mark, [pts], False, 255, max(1, radius * 2))
    for p in (pts[0], pts[-1]):
        cv2.circle(mark, tuple(p), radius, 255, -1)
    return mark


def cut(image, labels, iterations):
    if not np.any(labels & 1) or np.all(labels & 1):
        return (labels & 1) * 255
    # OpenCV needs five samples per Gaussian mixture on small objects.
    if min(np.count_nonzero(labels & 1), np.count_nonzero((labels & 1) == 0)) < 5:
        return (labels & 1) * 255
    fg_model = np.zeros((1, 65), np.float64)
    bg_model = np.zeros((1, 65), np.float64)
    cv2.grabCut(
        image, labels, None, bg_model, fg_model, iterations, cv2.GC_INIT_WITH_MASK
    )
    return (labels & 1) * 255


def select(image, prior, fg, bg):
    """Use the stroke as an appearance sample; only retain components connected to the subject."""
    if prior is None and not fg.any():
        return np.zeros(image.shape[:2], np.uint8)
    labels = np.full(image.shape[:2], cv2.GC_PR_BGD, np.uint8)
    if prior is None:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
        samples = lab[fg > 0]
        # Multiple colors in one stroke can all seed the foreground model.
        picks = samples[
            np.linspace(0, len(samples) - 1, min(12, len(samples)), dtype=int)
        ]
        dist = np.full(labels.shape, np.inf, np.float32)
        for col in picks:
            dist = np.minimum(dist, np.sum((lab - col) ** 2, axis=2))
        labels[dist < 36**2] = cv2.GC_PR_FGD
        # The least similar colors supply a background model even for edge-touching subjects.
        far = np.percentile(dist, 90)
        labels[(dist >= max(far, 45**2)) & (fg == 0)] = cv2.GC_BGD
        if not np.any(labels == cv2.GC_BGD):
            labels[[0, -1], :] = cv2.GC_BGD
            labels[:, [0, -1]] = cv2.GC_BGD
    else:
        labels[prior >= 128] = cv2.GC_PR_FGD
    labels[fg > 0] = cv2.GC_FGD
    labels[bg > 0] = cv2.GC_BGD
    mask = cut(image, labels, 3)
    _, parts = cv2.connectedComponents(mask, connectivity=8)
    seeds = (fg > 0) if prior is None else ((fg > 0) | (prior >= 128))
    ids = np.unique(parts[seeds & (mask > 0)])
    return np.where(np.isin(parts, ids), 255, 0).astype(np.uint8)


def refine(image, hard, band):
    """Estimate fractional alpha from local foreground and background colors in the painted band."""
    if not band.any():
        return hard
    a = hard.astype(np.float32) / 255
    zone = band.astype(np.float32) / 255
    # Erode both sampling regions so mixed edge pixels do not bias the color estimates.
    safe_fg = cv2.erode((a > 0.8).astype(np.float32), kernel(2))
    safe_bg = cv2.erode((a < 0.2).astype(np.float32), kernel(2))
    colors = image.astype(np.float32) / 255

    def local(weights):
        mass = cv2.GaussianBlur(weights, (0, 0), 7)
        sums = cv2.GaussianBlur(colors * weights[:, :, None], (0, 0), 7)
        return sums / np.maximum(mass[:, :, None], 1e-6), mass

    fg, wf = local(safe_fg)
    bg, wb = local(safe_bg)
    delta = fg - bg
    energy = np.sum(delta * delta, axis=2)
    est = np.clip(
        np.sum((colors - bg) * delta, axis=2) / np.maximum(energy, 1e-5), 0, 1
    )
    blend = zone * ((wf > 0.006) & (wb > 0.006) & (energy > 0.001))
    return np.rint(255 * (a * (1 - blend) + est * blend)).astype(np.uint8)


def propagate(previous, current, hard, band, chatter):
    if not hard.any():
        return hard.copy(), band.copy()
    prev = cv2.cvtColor(previous, cv2.COLOR_BGR2GRAY)
    now = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
    if min(prev.shape) < 16:
        return hard.copy(), band.copy()
    # Backward flow maps each new pixel to its location in the preceding frame.
    h, w = prev.shape
    scale = min(1.0, 640 / max(w, h))
    shape = (max(8, round(w * scale)), max(8, round(h * scale)))
    small_now = cv2.resize(now, shape, interpolation=cv2.INTER_AREA)
    small_prev = cv2.resize(prev, shape, interpolation=cv2.INTER_AREA)
    flow = cv2.calcOpticalFlowFarneback(
        small_now, small_prev, None, 0.5, 4, 23, 3, 7, 1.5, 0
    )
    if shape != (w, h):
        flow = cv2.resize(flow, (w, h))
        flow[:, :, 0] *= w / shape[0]
        flow[:, :, 1] *= h / shape[1]
    y, x = np.indices(prev.shape, dtype=np.float32)
    mx = x + flow[:, :, 0]
    my = y + flow[:, :, 1]
    prior = cv2.remap(hard, mx, my, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT)
    moved_band = cv2.remap(
        band, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT
    )
    r = max(3, round(min(hard.shape) * 0.018))
    ring = kernel(r)
    labels = np.full(prior.shape, cv2.GC_PR_BGD, np.uint8)
    labels[prior > 127] = cv2.GC_PR_FGD
    labels[cv2.dilate(prior, ring) == 0] = cv2.GC_BGD
    labels[cv2.erode(prior, ring) > 127] = cv2.GC_FGD
    # Restrict the graph to the moving subject and its surrounding background.
    bx, by, bw, bh = cv2.boundingRect(prior)
    if not bw:
        return prior, moved_band
    ys = slice(max(0, by - 2 * r), min(h, by + bh + 2 * r))
    xs = slice(max(0, bx - 2 * r), min(w, bx + bw + 2 * r))
    result = np.zeros_like(prior)
    result[ys, xs] = cut(current[ys, xs], labels[ys, xs].copy(), 1)
    if chatter:
        # Trust a warped edge when the underlying image still matches the previous frame.
        aligned = cv2.remap(prev, mx, my, cv2.INTER_LINEAR)
        error = cv2.absdiff(now, aligned).astype(np.float32)
        weight = (chatter / 100) * 0.8 * np.exp(-error / 18)
        result = np.rint((1 - weight) * result + weight * prior).astype(np.uint8)
    return result, moved_band


def finish(mask, settings):
    shift = int(settings.get("shift", 0))
    if shift:
        mask = (cv2.dilate if shift > 0 else cv2.erode)(mask, kernel(abs(shift)))
    sigma = settings.get("feather", 0)
    if sigma > 0:
        mask = cv2.GaussianBlur(mask, (0, 0), sigma)
    contrast = settings.get("contrast", 100)
    if contrast != 100:
        mask = np.clip(
            (mask.astype(np.float32) - 127.5) * (contrast / 100) + 127.5, 0, 255
        ).astype(np.uint8)
    return 255 - mask if settings.get("invert") else mask


class Frames:
    """Decode short, bounded windows; honor container rotation and presentation times through FFmpeg."""

    def __init__(self, asset, origin, step, first, last):
        self.asset = asset
        self.origin = origin
        self.step = step
        self.first = first
        self.last = last
        self.cache = {}

    def get(self, i):
        if self.asset["type"] == "IMAGE":
            i = 0
        if i in self.cache:
            return self.cache[i]
        start = (
            self.first + ((i - self.first) // 8) * 8
            if self.asset["type"] == "VIDEO"
            else 0
        )
        count = min(8, self.last - start + 1) if self.asset["type"] == "VIDEO" else 1
        args = [e.FF, "-v", "error", "-nostdin", "-threads", "2"]
        if self.asset["type"] == "VIDEO":
            args += ["-ss", f"{max(0, self.origin + start * self.step) / e.US:.9f}"]
        filters = "scale=w='min(iw,1280)':h='min(ih,1280)':force_original_aspect_ratio=decrease,setsar=1"
        if self.asset["type"] == "VIDEO":
            filters += f",tpad=stop_mode=clone:stop_duration=1,fps={e.US / self.step:.9f}:start_time=0"
        args += [
            "-i",
            self.asset["uri"],
            "-map",
            "0:v:0",
            "-vf",
            filters,
            "-frames:v",
            str(count),
            "-threads",
            "1",
            "-c:v",
            "bmp",
            "-pix_fmt",
            "bgr24",
            "-f",
            "image2pipe",
            "pipe:1",
        ]
        proc = subprocess.run(args, capture_output=True, creationflags=e.FLAGS)
        raw = proc.stdout
        pos = 0
        cache = {}
        while pos + 14 <= len(raw) and raw[pos : pos + 2] == b"BM":
            size = struct.unpack_from("<I", raw, pos + 2)[0]
            if size < 14 or pos + size > len(raw):
                break
            frame = cv2.imdecode(
                np.frombuffer(raw, np.uint8, size, pos), cv2.IMREAD_COLOR
            )
            if frame is None:
                break
            cache[start + len(cache)] = frame
            pos += size
        if i not in cache:
            raise ValueError(
                "Could not decode the selected source frame. "
                + proc.stderr.decode(errors="replace")[-350:]
            )
        self.cache = cache
        return cache[i]


class Session:
    def __init__(self, asset, clip, fps):
        self.data = copy.deepcopy(
            clip.get("roto")
            or dict(
                originUs=clip["sourceInUs"],
                stepUs=e.US * clip.get("speed", 1) / fps,
                keys={},
                frames={},
                frozen=False,
                matte=DEFAULT_MATTE.copy(),
            )
        )
        d = self.data
        self.origin = d["originUs"]
        self.step = d["stepUs"]
        self.first = round((clip["sourceInUs"] - self.origin) / self.step)
        self.last = max(
            self.first,
            math.ceil((clip["sourceOutUs"] - self.origin) / self.step - 1e-6) - 1,
        )
        if asset["type"] == "IMAGE":
            self.first = self.last = 0
            d["still"] = True
        self.source = Frames(asset, self.origin, self.step, self.first, self.last)
        self.cache = OrderedDict()

    def anchors(self):
        return sorted(int(x) for x in self.data["keys"])

    def _remember(self, i, anchor, hard, band):
        self.cache[i] = (anchor, hard, band)
        self.cache.move_to_end(i)
        if len(self.cache) > 12:
            self.cache.popitem(last=False)

    def state(self, i, tick=lambda: None):
        keys = self.anchors()
        if not keys:
            blank = np.zeros(self.source.get(i).shape[:2], np.uint8)
            return blank, blank.copy()
        anchor = min(keys, key=lambda k: (abs(k - i), k))
        # A split can leave the nearest saved correction outside this clip's trimmed range.
        self.source.first = min(self.source.first, anchor)
        self.source.last = max(self.source.last, anchor)
        key = self.data["keys"][str(anchor)]
        direction = 1 if i >= anchor else -1
        candidates = [
            k
            for k, (a, _, __) in self.cache.items()
            if a == anchor and min(i, anchor) <= k <= max(i, anchor)
        ]
        if candidates:
            start = min(candidates, key=lambda k: abs(i - k))
            _, hard, band = self.cache[start]
        else:
            start = anchor
            hard = decoded(key["mask"])
            band = decoded(key["band"])
        for j in range(start + direction, i + direction, direction):
            tick()
            previous = self.source.get(j - direction)
            current = self.source.get(j)
            hard, band = propagate(
                previous, current, hard, band, self.data.get("chatter", 35)
            )
            self._remember(j, anchor, hard, band)
        return hard, band

    def alpha(self, i, tick=lambda: None):
        stored = self.data["frames"].get(str(i))
        if stored:
            return decoded(stored)
        hard, band = self.state(i, tick)
        return refine(self.source.get(i), hard, band)

    def stroke(self, i, points, radius, tool, subtract=False):
        if self.data["frozen"]:
            raise ValueError("Unfreeze before painting.")
        if not self.anchors() and (tool == "edge" or subtract):
            raise ValueError("Mark the foreground with Roto Brush first.")
        img = self.source.get(i)
        hard, band = self.state(i)
        mark = brush(hard.shape, points, radius)
        key = self.data["keys"].get(str(i), {})
        fg = decoded(key["fg"]) if "fg" in key else np.zeros_like(hard)
        bg = decoded(key["bg"]) if "bg" in key else np.zeros_like(hard)
        if tool == "edge":
            band = band.copy()
            band[mark > 0] = 0 if subtract else 255
        else:
            fg[mark > 0] = 0 if subtract else 255
            bg[mark > 0] = 255 if subtract else 0
            hard = select(img, hard if self.anchors() else None, fg, bg)
        self.data["keys"][str(i)] = {
            "mask": encoded(hard),
            "band": encoded(band),
            "fg": encoded(fg),
            "bg": encoded(bg),
        }
        self.data["frames"] = {}
        self.cache.clear()

    def span(self):
        lo, hi = self.data.get("span", (self.first, self.last))
        return max(self.first, lo), min(self.last, hi)

    def bake(self, progress):
        if not self.anchors():
            raise ValueError("Paint a foreground stroke first.")
        # Work outwards from each correction. Reuse adjacent flow, including on the backward pass.
        groups = {}
        keys = self.anchors()
        lo, hi = self.span()
        for i in range(lo, hi + 1):
            a = min(keys, key=lambda k: (abs(k - i), k))
            groups.setdefault(a, []).append(i)
        staged = dict(self.data["frames"])
        done = 0
        for anchor, indices in groups.items():
            order = [i for i in reversed(indices) if i < anchor] + [
                i for i in indices if i >= anchor
            ]
            for i in order:
                progress(done)
                if str(i) not in staged:
                    staged[str(i)] = encoded(self.alpha(i, lambda: progress(done)))
                done += 1
        progress(done)
        self.data["frames"] = staged
        self.data["size"] = list(self.source.get(self.first).shape[:2])


def write_sequence(roto, source_us, delta, count, path, stop):
    """Write a frame-aligned greyscale PNG stream for both preview and export."""
    h, w = roto["size"]
    frames = roto["frames"]
    last_id = None
    payload = None
    with path.open("wb") as stream:
        for i in range(count):
            if stop.is_set():
                raise InterruptedError("Cancelled")
            key = (
                "0"
                if roto.get("still")
                else str(
                    round((source_us + i * delta - roto["originUs"]) / roto["stepUs"])
                )
            )
            if i == 0 or key != last_id:
                s = frames.get(key)
                if (
                    "span" in roto
                    and not roto["span"][0] <= int(key) <= roto["span"][1]
                ):
                    s = None
                if s and roto["matte"] == DEFAULT_MATTE:
                    payload = base64.b64decode(s)
                else:
                    alpha = (
                        finish(decoded(s), roto["matte"])
                        if s
                        else np.full((h, w), 255, np.uint8)
                    )
                    ok, buf = cv2.imencode(".png", alpha)
                    if not ok:
                        raise ValueError("Could not build roto mask stream.")
                    payload = buf.tobytes()
                last_id = key
            stream.write(payload)
