"""In-app updates from GitHub Releases.

check()    -> latest release; emits `available` when it is newer than APP_VERSION
download() -> LinguaFlow-Setup.exe into %TEMP%, size and SHA-256 verified
apply()    -> starts the installer in --update mode; the caller then quits and
              the installer replaces the program files and relaunches LinguaFlow.

Installs made by the installer carry linguaflow-install.json in the install
folder. Source checkouts (run.bat) can't self-update: they get a link to the
release page instead.
"""
from __future__ import annotations

import hashlib
import logging
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import httpx
from PySide6.QtCore import QObject, QTimer, Signal

from ..config import APP_VERSION, UPDATE_REPO

log = logging.getLogger(__name__)
API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{UPDATE_REPO}/releases/latest"
ASSET = "LinguaFlow-Setup.exe"
MARKER = "linguaflow-install.json"
CHECK_EVERY_MS = 6 * 3600 * 1000
APP_ROOT = Path(__file__).resolve().parents[2]       # folder with main.py


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", v or "")[:4]) or (0,)


def install_dir() -> Path | None:
    """Folder created by the installer, or None for a source checkout."""
    d = APP_ROOT.parent
    return d if (d / MARKER).exists() else None


class Updater(QObject):
    available = Signal(dict)       # {version, notes, page, url, size, digest}
    uptodate = Signal()
    progress = Signal(float)       # 0..1 while downloading
    ready = Signal(str)            # path of the downloaded installer
    error = Signal(str)

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self.latest: dict | None = None
        self.busy = False
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_EVERY_MS)
        self._timer.timeout.connect(lambda: self.check(manual=False))

    def start(self):
        if self.s.auto_update:
            QTimer.singleShot(6000, lambda: self.check(manual=False))
            self._timer.start()

    def set_auto(self, on: bool):
        self._timer.start() if on else self._timer.stop()

    @property
    def can_self_update(self) -> bool:
        return install_dir() is not None

    # ── check ──────────────────────────────────────────────────────────
    def check(self, manual=True):
        threading.Thread(target=self._check, args=(manual,), name="update-check", daemon=True).start()

    def _check(self, manual):
        try:
            r = httpx.get(API, timeout=10, follow_redirects=True,
                          headers={"Accept": "application/vnd.github+json",
                                   "User-Agent": f"LinguaFlow/{APP_VERSION}"})
            r.raise_for_status()
            rel = r.json()
            version = rel.get("tag_name", "").lstrip("vV")
            if parse_version(version) <= parse_version(APP_VERSION):
                if manual:
                    self.uptodate.emit()
                return
            if not manual and version == self.s.skipped_version:
                return
            asset = next((a for a in rel.get("assets", []) if a.get("name") == ASSET), None)
            info = {"version": version, "notes": (rel.get("body") or "").strip(),
                    "page": rel.get("html_url") or RELEASES_PAGE,
                    "url": asset["browser_download_url"] if asset else "",
                    "size": int(asset.get("size") or 0) if asset else 0,
                    "digest": (asset.get("digest") or "") if asset else ""}
            self.latest = info
            log.info("update available: %s", version)
            self.available.emit(info)
        except Exception as e:
            log.info("update check failed: %s", e)
            if manual:
                self.error.emit(f"Не удалось проверить обновления: {e}")

    # ── download ───────────────────────────────────────────────────────
    def download(self):
        info = self.latest
        if self.busy or not info or not info.get("url"):
            return
        self.busy = True
        threading.Thread(target=self._download, args=(info,), name="update-download", daemon=True).start()

    def _download(self, info):
        try:
            folder = Path(tempfile.gettempdir()) / "linguaflow_update"
            folder.mkdir(exist_ok=True)
            dest = folder / f"LinguaFlow-Setup-{info['version']}.exe"
            part = folder / f"LinguaFlow-Setup-{info['version']}.part"
            sha = hashlib.sha256()
            with httpx.stream("GET", info["url"], timeout=httpx.Timeout(30, read=60), follow_redirects=True,
                              headers={"User-Agent": f"LinguaFlow/{APP_VERSION}"}) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or info.get("size") or 0)
                got = 0
                with open(part, "wb") as f:
                    for chunk in r.iter_bytes(256 * 1024):
                        f.write(chunk)
                        sha.update(chunk)
                        got += len(chunk)
                        if total:
                            self.progress.emit(got / total)
            if info.get("size") and part.stat().st_size != info["size"]:
                raise RuntimeError("файл скачался не полностью")
            digest = info.get("digest", "")
            if digest.startswith("sha256:") and digest.split(":", 1)[1].lower() != sha.hexdigest():
                raise RuntimeError("контрольная сумма не совпала")
            part.replace(dest)
            self.ready.emit(str(dest))
        except Exception as e:
            log.warning("update download failed: %s", e)
            self.error.emit(f"Не удалось скачать обновление: {e}")
        finally:
            self.busy = False

    # ── apply ──────────────────────────────────────────────────────────
    def apply(self, setup_path: str) -> bool:
        d = install_dir()
        if d is None:
            return False
        # cwd outside the install folder, or Windows won't let the installer replace it
        subprocess.Popen([setup_path, "--update", "--dir", str(d)], cwd=str(Path(setup_path).parent),
                         creationflags=0x00000008, close_fds=True)   # DETACHED_PROCESS
        return True
