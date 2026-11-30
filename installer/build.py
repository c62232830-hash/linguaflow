"""Build LinguaFlow-Setup.exe.

    .venv\\Scripts\\python installer\\build.py

1. renders the app icon (linguaflow.ico),
2. packs the application files into payload.zip,
3. bundles setup.py + payload into one exe with PyInstaller.
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
DIST = HERE / "dist"
SKIP_DIRS = {".venv", ".git", "installer", "__pycache__", ".claude"}


def make_icon(path: Path):
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication

    from app.ui.widgets import LogoMark
    app = QApplication.instance() or QApplication([])
    img = QImage(256, 256, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    mark = LogoMark(256)
    mark.setAttribute(Qt.WA_TranslucentBackground)
    p = QPainter(img)
    mark.render(p, mark.rect().topLeft())
    p.end()
    if not img.save(str(path), "ICO"):
        raise SystemExit("Не удалось сохранить иконку (нет плагина ICO в Qt)")
    del app


def make_payload(path: Path, icon: Path):
    n = 0
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(ROOT.rglob("*")):
            rel = f.relative_to(ROOT)
            if f.is_dir() or SKIP_DIRS & set(rel.parts) or f.suffix in (".log", ".pyc"):
                continue
            z.write(f, rel.as_posix())
            n += 1
        z.write(icon, "linguaflow.ico")
    print(f"payload: {n + 1} files, {path.stat().st_size // 1024} KB")


def main():
    BUILD.mkdir(exist_ok=True)
    icon = BUILD / "linguaflow.ico"
    make_icon(icon)
    make_payload(BUILD / "payload.zip", icon)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pyinstaller"], check=True)
    sep = ";"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "LinguaFlow-Setup", "--icon", str(icon),
        "--add-data", f"{BUILD / 'payload.zip'}{sep}.", "--add-data", f"{icon}{sep}.",
        "--distpath", str(DIST), "--workpath", str(BUILD / "pyi"), "--specpath", str(BUILD),
        "--exclude-module", "numpy", "--exclude-module", "tkinter",
        str(HERE / "setup.py"),
    ], check=True)
    exe = DIST / "LinguaFlow-Setup.exe"
    print(f"OK: {exe}  ({exe.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
