"""Build the self-contained 64-bit Windows installer, on Windows or Linux (NSIS 3 required)."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

here = Path(__file__).resolve().parent
root = here.parents[1]
modules = {"Core", "Gui", "Widgets", "Network", "Multimedia", "MultimediaWidgets"}
qt_dll = modules | {"OpenGL", "OpenGLWidgets", "Svg"}


def needed(n):
    p = Path(n)
    name = p.name
    low = name.lower()
    if n.startswith("shiboken6/"):
        return p.suffix in (".py", ".dll", ".pyd")
    if not n.startswith("PySide6/"):
        return False
    if n.startswith("PySide6/support/") or n in (
        "PySide6/__init__.py",
        "PySide6/_config.py",
        "PySide6/_git_pyside_version.py",
    ):
        return p.suffix == ".py"
    if name == "qpdf.dll":
        return False
    if n.startswith("PySide6/plugins/"):
        return any(
            part in n
            for part in [
                "/platforms/qwindows.dll",
                "/platforms/qoffscreen.dll",
                "/multimedia/",
                "/imageformats/",
                "/styles/",
            ]
        )
    if len(p.parts) != 2:
        return False
    if name.startswith("Qt6") and name.endswith(".dll"):
        return name[3:-4] in qt_dll
    if name.startswith("Qt") and name.endswith(".pyd"):
        return name[2:-4] in modules
    return p.suffix == ".dll" and (
        low.startswith(
            (
                "msv",
                "vcr",
                "pyside6.abi3",
                "avcodec-",
                "avformat-",
                "avutil-",
                "swresample-",
                "swscale-",
                "concrt",
                "opengl32sw",
            )
        )
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--makensis", default="makensis")
    opts = ap.parse_args()
    cache = opts.cache.resolve()
    out = opts.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    cache.mkdir(exist_ok=True, parents=True)
    build = out / "payload"
    build.mkdir(exist_ok=False)
    py = cache / "python.zip"
    if not py.exists():
        urllib.request.urlretrieve(
            "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip", py
        )
    checks = {}
    for line in (here / "packages.sha256").read_text().splitlines():
        digest, name = line.split()
        checks[name] = digest
    if not all((cache / n).is_file() for n in checks):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "--only-binary=:all:",
                "--platform",
                "win_amd64",
                "--python-version",
                "311",
                "-d",
                str(cache),
                "PySide6-Essentials==6.8.3",
                "PySide6-Addons==6.8.3",
                "shiboken6==6.8.3",
                "imageio-ffmpeg==0.6.0",
                "numpy==1.26.4",
                "opencv-python-headless==4.10.0.84",
            ],
            check=True,
        )
    for name, digest in checks.items():
        if hashlib.sha256((cache / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError("Checksum mismatch: " + name)
    with zipfile.ZipFile(py) as z:
        z.extractall(build)
    licenses = build / "licenses"
    licenses.mkdir()
    for name in checks:
        if not name.endswith(".whl"):
            continue
        with zipfile.ZipFile(cache / name) as z:
            for n in z.namelist():
                if (
                    n.startswith(("cv2/", "numpy/", "numpy.libs/"))
                    and "/tests/" not in n
                    and not n.endswith("/")
                ):
                    z.extract(n, build)
                elif needed(n):
                    z.extract(n, build)
                elif n.endswith(".exe") and "ffmpeg-win-" in n:
                    (build / "ffmpeg.exe").write_bytes(z.read(n))
                elif ".dist-info/" in n and Path(n).name.startswith(
                    ("LICENSE", "License", "COPYING", "METADATA")
                ):
                    (licenses / (name.split("-")[0] + "-" + Path(n).name)).write_bytes(
                        z.read(n)
                    )
    (build / "qt.conf").write_text(
        "[Paths]\nPrefix=PySide6\nPlugins=plugins\n", encoding="ascii"
    )
    for n in ("editor.py", "engine.py", "roto.py", "roto_panel.py"):
        shutil.copy2(root / "desktop" / n, build / n)
    shutil.copy2(root / "branding/amiri-cut-logo.png", build)
    fonts = root / "app/src/main/assets/fonts"
    shutil.copy2(fonts / "Vazirmatn-Regular.ttf", build)
    shutil.copy2(fonts / "Vazirmatn-OFL.txt", licenses)
    shutil.copy2(here / "amiri.ico", build)
    shutil.copy2(here / "THIRD-PARTY.txt", licenses)
    for f in (here / "licenses").glob("*"):
        shutil.copy2(f, licenses)
    cmd = [opts.makensis]
    flag = "/" if os.name == "nt" else "-"
    cmd.extend(
        [
            flag + "V2",
            flag + "DOUT=" + str(out),
            flag + "DPAYLOAD=" + str(build),
            flag + "DICONFILE=" + str(here / "amiri.ico"),
            str(here / "installer.nsi"),
        ]
    )
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
