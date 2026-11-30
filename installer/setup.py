"""LinguaFlow Setup — branded installer and uninstaller.

Built into a single LinguaFlow-Setup.exe with PyInstaller (see build.ps1).
Per-user install, no admin rights:

  <folder>\\linguaflow\\   application files (embedded payload.zip)
  <folder>\\python\\       private Python 3.12 (official embeddable build)
  <folder>\\uninstall.exe  copy of this setup, runs with --uninstall

Command line (for automation and tests):
  --silent --dir PATH --no-gpu --no-models --no-desktop
  --uninstall [--silent] [--purge] [--dir PATH]
"""
from __future__ import annotations

import argparse
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
import zipfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget, QVBoxLayout,
                               QWidget)

APP = "LinguaFlow"
VERSION = "1.2.3"
PY_VER = "3.12.10"
PY_URL = f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip"
GETPIP_URL = "https://bootstrap.pypa.io/get-pip.py"
UNINST_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\LinguaFlow"
MARKER = "linguaflow-install.json"   # proves a folder was created by this installer
NO_WINDOW = 0x08000000
DETACHED = 0x00000008
ACCENT, ACCENT2 = QColor("#3DA9FF"), QColor("#9B5CFF")


def resource(name: str) -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / name


def default_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / APP


def app_data_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / APP


def has_nvidia() -> bool:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        return subprocess.run([exe, "-L"], capture_output=True, timeout=8,
                              creationflags=NO_WINDOW).returncode == 0
    except Exception:
        return False


def foreign_conflict(d: Path) -> str:
    """Never overwrite folders this installer did not create (e.g. a source checkout)."""
    if (d / MARKER).exists():
        return ""
    taken = [n for n in ("linguaflow", "python", "uninstall.exe") if (d / n).exists()]
    if taken:
        return (f"В папке {d} уже есть {', '.join(taken)}, созданные не установщиком. "
                f"Чтобы ничего не повредить, выберите другую папку, например {d.parent / 'LinguaFlow-App'}.")
    return ""


def free_gb(path: Path) -> float:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 1e9
    except OSError:
        return 0.0


def ps(script: str, env: dict | None = None):
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-Command", script], capture_output=True, timeout=60, creationflags=NO_WINDOW,
                   env={**os.environ, **(env or {})})


def make_shortcuts(d: Path, desktop: bool):
    env = {"LF_TARGET": str(d / "python" / "pythonw.exe"), "LF_DIR": str(d / "linguaflow"),
           "LF_ICON": str(d / "linguaflow" / "linguaflow.ico"), "LF_DESKTOP": "1" if desktop else "0"}
    ps("$w=New-Object -ComObject WScript.Shell;"
       "$dirs=@([Environment]::GetFolderPath('Programs'));"
       "if($env:LF_DESKTOP -eq '1'){ $dirs += [Environment]::GetFolderPath('Desktop') };"
       "foreach($x in $dirs){ $s=$w.CreateShortcut((Join-Path $x 'LinguaFlow.lnk'));"
       "$s.TargetPath=$env:LF_TARGET; $s.Arguments='main.py'; $s.WorkingDirectory=$env:LF_DIR;"
       "$s.IconLocation=$env:LF_ICON; $s.Description='LinguaFlow - Live Translation AI'; $s.Save() }", env)


def remove_shortcuts():
    ps("foreach($x in @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'))){"
       " Remove-Item -LiteralPath (Join-Path $x 'LinguaFlow.lnk') -ErrorAction SilentlyContinue }")


def register_uninstall(d: Path):
    size_kb = sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINST_KEY) as k:
        for name, val in (("DisplayName", "LinguaFlow — Live Translation AI"), ("DisplayVersion", VERSION),
                          ("Publisher", APP), ("InstallLocation", str(d)),
                          ("DisplayIcon", str(d / "linguaflow" / "linguaflow.ico")),
                          ("UninstallString", f'"{d / "uninstall.exe"}" --uninstall'),
                          ("QuietUninstallString", f'"{d / "uninstall.exe"}" --uninstall --silent')):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, min(size_kb, 0xFFFFFFFF))
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def schedule_self_delete(d: Path):
    """uninstall.exe can't delete itself while running: cmd removes it after we exit."""
    subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 3 >nul & del /f /q "{d / "uninstall.exe"}" & rmdir "{d}"',
                     creationflags=NO_WINDOW | DETACHED, close_fds=True)


def stop_app(d: Path, wait_s: int = 12):
    """Wait for LinguaFlow running from this folder to exit (it quits itself before an update),
    then force-close whatever is left so the files can be replaced."""
    ps(f"$d='{d}\\*'; $t=0; "
       f"while(($p=@(Get-Process python,pythonw -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like $d }})).Count -and $t -lt {wait_s * 2})"
       "{ Start-Sleep -Milliseconds 500; $t++ }; if($p.Count){ $p | Stop-Process -Force; Start-Sleep 1 }")


def update_options(d: Path) -> tuple[bool, bool, bool]:
    """Keep what the user chose at install time: (gpu, models, desktop)."""
    gpu = (d / "python" / "Lib" / "site-packages" / "nvidia").exists()
    return gpu, False, False          # models are already cached; desktop shortcut is left as is


def launch_app(d: Path):
    subprocess.Popen([str(d / "python" / "pythonw.exe"), "main.py"], cwd=d / "linguaflow",
                     creationflags=DETACHED, close_fds=True)


# ════════════════════════════════════════════════════════════════ workers
class Cancelled(Exception):
    pass


class InstallWorker(QThread):
    progress = Signal(float)
    status = Signal(str)
    log = Signal(str)
    finished_ok = Signal(bool, str)

    def __init__(self, target: Path, gpu: bool, models: bool, desktop: bool):
        super().__init__()
        self.target, self.gpu, self.models, self.desktop = target, gpu, models, desktop
        self.cancelled = False
        self._proc: subprocess.Popen | None = None
        self._p = 0.0
        self._logf = None

    def cancel(self):
        self.cancelled = True
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def _log(self, text: str):
        if self._logf:
            self._logf.write(f"{time.strftime('%H:%M:%S')} {text}\n")
            self._logf.flush()
        self.log.emit(text)

    def _set(self, p: float):
        self._p = max(self._p, min(1.0, p))
        self.progress.emit(self._p)

    def _check(self):
        if self.cancelled:
            raise Cancelled()

    def _download(self, url: str, dest: Path, p0: float, p1: float):
        self._log(f"Загрузка {url}")
        req = urllib.request.Request(url, headers={"User-Agent": f"{APP}-Setup/{VERSION}"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                self._check()
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total:
                    self._set(p0 + (p1 - p0) * got / total)

    def _run(self, args: list[str], p0: float, p1: float, cwd: Path | None = None, expect_lines=400):
        self._log("> " + " ".join(args))
        self._proc = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, encoding="utf-8", errors="replace",
                                      creationflags=NO_WINDOW)
        n, tail = 0, []
        mb_total = 0.0                   # megabytes downloaded in this command
        cur_name, cur_done, last_ui, t_file, b_file = "", 0, 0.0, time.monotonic(), 0
        for line in self._proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            prog = re.match(r"Progress (\d+) of (\d+)", line)
            if prog:
                # pip --progress-bar raw: byte counter of the current download
                done, total = int(prog.group(1)), int(prog.group(2))
                mb_total += max(0, done - cur_done) / 1e6
                cur_done = done
                now = time.monotonic()
                if now - last_ui > 0.25 or done >= total:
                    last_ui = now
                    speed = (done - b_file) / 1e6 / max(0.001, now - t_file)
                    self.status.emit(f"Загрузка {cur_name}: {done / 1e6:.0f} из {total / 1e6:.0f} МБ "
                                     f"({100 * done // max(1, total)}%) · {speed:.1f} МБ/с")
                    self._set(p0 + (p1 - p0) * (1 - math.exp(-(n + mb_total / 6) / expect_lines)))
                continue
            tail = (tail + [line])[-25:]
            self._log(line)
            n += 1
            self._set(p0 + (p1 - p0) * (1 - math.exp(-(n + mb_total / 6) / expect_lines)))
            m = re.match(r"\s*(Collecting|Downloading|Installing collected packages|STAGE)\s*:?\s*(.*)", line)
            if m:
                what = m.group(2).split(" ")[0][:60]
                if m.group(1) == "Downloading":
                    cur_name = re.sub(r"-\d.*", "", what)          # "nvidia_cudnn_cu12-9.28…whl" -> name
                    cur_done, t_file, b_file = 0, time.monotonic(), 0
                self.status.emit({"Collecting": f"Пакет {what}", "Downloading": f"Загрузка {what}",
                                  "STAGE": f"Модель {what}"}.get(m.group(1), "Устанавливаю пакеты — это может занять пару минут…"))
        code = self._proc.wait()
        self._check()
        if code != 0:
            raise RuntimeError(f"Команда завершилась с кодом {code}:\n" + "\n".join(tail[-8:]))
        self._set(p1)

    def run(self):
        d = self.target
        try:
            conflict = foreign_conflict(d)
            if conflict:
                raise RuntimeError(conflict)
            d.mkdir(parents=True, exist_ok=True)
            (d / MARKER).write_text(f'{{"app": "{APP}", "version": "{VERSION}"}}\n', "utf-8")
            self._logf = open(d / "install.log", "a", encoding="utf-8")
            self._log(f"{APP} {VERSION} -> {d}  (GPU: {self.gpu}, модели: {self.models})")
            appdir, pydir = d / "linguaflow", d / "python"
            py = pydir / "python.exe"

            self.status.emit("Копирую файлы приложения…")
            if appdir.exists():
                self.status.emit("Жду закрытия LinguaFlow…")
                stop_app(d)
                self.status.emit("Копирую файлы приложения…")
                # upgrade of our own install (MARKER checked above): move the old version aside
                # first, so a locked file can't leave a half-deleted program behind
                old = d / "linguaflow.old"
                shutil.rmtree(old, ignore_errors=True)
                for attempt in range(10):
                    try:
                        appdir.rename(old)
                        break
                    except OSError:
                        if attempt == 9:
                            raise RuntimeError("Файлы LinguaFlow заняты другой программой. "
                                               "Закройте LinguaFlow и нажмите «Повторить».")
                        time.sleep(1)
            with zipfile.ZipFile(resource("payload.zip")) as z:
                z.extractall(appdir)
            shutil.rmtree(d / "linguaflow.old", ignore_errors=True)
            self._set(0.03)

            if not py.exists():
                self.status.emit(f"Скачиваю Python {PY_VER}…")
                tmp = Path(tempfile.mkdtemp(prefix="lf_setup_"))
                pyzip = tmp / "python.zip"
                self._download(PY_URL, pyzip, 0.03, 0.08)
                with zipfile.ZipFile(pyzip) as z:
                    z.extractall(pydir)
                shutil.rmtree(tmp, ignore_errors=True)
            pth = next(pydir.glob("python3*._pth"))
            # embeddable Python: enable site-packages and put the app folder on sys.path
            pth.write_text(f"{pth.stem}.zip\n.\nLib\\site-packages\n..\\linguaflow\nimport site\n", "utf-8")
            (pydir / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
            self._set(0.09)

            if not (pydir / "Scripts" / "pip.exe").exists():
                self.status.emit("Устанавливаю pip…")
                gp = pydir / "get-pip.py"
                self._download(GETPIP_URL, gp, 0.09, 0.1)
                self._run([str(py), str(gp), "--no-warn-script-location", "--disable-pip-version-check"],
                          0.1, 0.13, expect_lines=15)

            self.status.emit("Устанавливаю компоненты — это самый долгий шаг…")
            reqs = (appdir / "requirements.txt").read_text("utf-8").splitlines()
            if not self.gpu:
                reqs = [r for r in reqs if not r.strip().lower().startswith("nvidia-")]
            rfile = pydir / "lf-requirements.txt"
            rfile.write_text("\n".join(reqs) + "\n", "utf-8")
            p_deps = 0.72 if self.models else 0.94
            self._run([str(py), "-m", "pip", "install", "--no-warn-script-location",
                       "--disable-pip-version-check", "--prefer-binary", "--progress-bar", "raw",
                       "-r", str(rfile)],
                      0.13, p_deps, expect_lines=160 if self.gpu else 120)

            if self.models:
                self.status.emit("Скачиваю модели распознавания и перевода (~1,1 ГБ)…")
                self._run([str(py), "-m", "app.preload", "small"], p_deps, 0.95, cwd=appdir, expect_lines=4)

            self.status.emit("Создаю ярлыки…")
            make_shortcuts(d, self.desktop)
            if getattr(sys, "frozen", False):
                shutil.copy2(sys.executable, d / "uninstall.exe")
            register_uninstall(d)
            self._set(1.0)
            self._log("Установка завершена")
            self.finished_ok.emit(True, "")
        except Cancelled:
            self._log("Установка отменена")
            self.finished_ok.emit(False, "Установка отменена.")
        except Exception as e:
            self._log(f"ОШИБКА: {e}")
            self.finished_ok.emit(False, str(e))
        finally:
            if self._logf:
                self._logf.close()


class UninstallWorker(QThread):
    progress = Signal(float)
    status = Signal(str)
    log = Signal(str)
    finished_ok = Signal(bool, str)

    def __init__(self, target: Path, purge: bool):
        super().__init__()
        self.target, self.purge = target, purge

    def run(self):
        d = self.target
        try:
            if not (d / MARKER).exists():
                raise RuntimeError(f"В папке {d} нет LinguaFlow, установленного установщиком. Ничего не удалено.")
            self.status.emit("Закрываю LinguaFlow…")
            ps(f"Get-Process python,pythonw -ErrorAction SilentlyContinue | "
               f"Where-Object {{ $_.Path -like '{d}\\*' }} | Stop-Process -Force")
            self.progress.emit(0.15)
            self.status.emit("Удаляю ярлыки…")
            remove_shortcuts()
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINST_KEY)
            except OSError:
                pass
            self.progress.emit(0.3)
            for i, sub in enumerate(("linguaflow", "python")):
                self.status.emit(f"Удаляю {sub}…")
                shutil.rmtree(d / sub, ignore_errors=True)
                self.progress.emit(0.3 + 0.3 * (i + 1))
            for f in ("install.log", MARKER):
                try:
                    (d / f).unlink()
                except OSError:
                    pass
            if self.purge:
                self.status.emit("Удаляю настройки, историю и модели…")
                shutil.rmtree(app_data_dir(), ignore_errors=True)
            self.progress.emit(1.0)
            self.finished_ok.emit(True, "")
        except Exception as e:
            self.finished_ok.emit(False, str(e))


# ════════════════════════════════════════════════════════════════ UI
QSS = """
* { font-family: "Segoe UI Variable Display", "Segoe UI"; color: #F3F5F9; font-size: 13px; }
QLabel#h1 { font-size: 26px; font-weight: 600; }
QLabel#muted { color: #8B91A1; }
QLabel#hint { color: #8B91A1; font-size: 12px; }
QLabel#warn { color: #FFC14D; font-size: 12px; }
QLineEdit { background: rgba(255,255,255,12); border: 1px solid rgba(255,255,255,30); border-radius: 10px; padding: 9px 12px; }
QLineEdit:focus { border-color: #3DA9FF; }
QPushButton { background: rgba(255,255,255,12); border: 1px solid rgba(255,255,255,28); border-radius: 12px; padding: 10px 18px; }
QPushButton:hover { background: rgba(255,255,255,22); }
QPushButton:disabled { color: #555B6B; }
QPushButton#primary { border: none; font-weight: 600; color: white;
  background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #3DA9FF, stop:1 #9B5CFF); }
QPushButton#primary:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #5BB8FF, stop:1 #AC77FF); }
QPushButton#primary:disabled { background: rgba(255,255,255,14); color: #8B91A1; }
QPushButton#close { border: none; background: transparent; font-size: 14px; color: #8B91A1; padding: 0; }
QPushButton#close:hover { color: white; background: rgba(255,92,122,160); border-radius: 8px; }
QCheckBox { spacing: 10px; padding: 5px 0; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 6px; border: 1px solid rgba(255,255,255,60); background: rgba(255,255,255,8); }
QCheckBox::indicator:checked { border: none; background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #3DA9FF, stop:1 #9B5CFF); }
QCheckBox:disabled { color: #8B91A1; }
QProgressBar { background: rgba(255,255,255,14); border: none; border-radius: 4px; max-height: 8px; }
QProgressBar::chunk { border-radius: 4px; background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #3DA9FF, stop:1 #9B5CFF); }
QPlainTextEdit { background: rgba(0,0,0,70); border: 1px solid rgba(255,255,255,18); border-radius: 10px;
  font-family: Consolas; font-size: 11px; color: #8B91A1; padding: 6px; }
QScrollBar:vertical { width: 6px; background: transparent; }
QScrollBar::handle:vertical { background: rgba(255,255,255,40); border-radius: 3px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""


def paint_logo(p: QPainter, r: QRectF):
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, ACCENT)
    g.setColorAt(1, ACCENT2)
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(r, r.width() * 0.3, r.width() * 0.3)
    pen = QPen(QColor(255, 255, 255, 235), max(1.5, r.width() * 0.08))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    cx, cy = r.center().x(), r.center().y()
    for i, h in enumerate((0.22, 0.42, 0.62, 0.38, 0.2)):
        x = cx + (i - 2) * r.width() * 0.15
        p.drawLine(QPointF(x, cy - r.height() * h / 2), QPointF(x, cy + r.height() * h / 2))


class Steps(QWidget):
    def __init__(self, names, subtitle):
        super().__init__()
        self.names, self.subtitle, self.index = names, subtitle, 0
        self.setFixedWidth(220)

    def set(self, i):
        self.index = i
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        paint_logo(p, QRectF(26, 28, 34, 34))
        f = QFont(self.font())
        f.setPixelSize(17)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(QColor("#F3F5F9"))
        p.drawText(QRectF(70, 27, 150, 20), Qt.AlignLeft | Qt.AlignVCenter, APP)
        f.setPixelSize(11)
        f.setWeight(QFont.Normal)
        p.setFont(f)
        p.setPen(QColor("#8B91A1"))
        p.drawText(QRectF(70, 46, 150, 18), Qt.AlignLeft | Qt.AlignVCenter, f"{self.subtitle} · v{VERSION}")
        y = 112
        f.setPixelSize(13)
        for i, n in enumerate(self.names):
            done, cur = i < self.index, i == self.index
            if cur:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(61, 169, 255, 38))
                p.drawRoundedRect(QRectF(16, y - 17, 188, 34), 12, 12)
            p.setPen(QPen(ACCENT if (cur or done) else QColor(255, 255, 255, 50), 1.5))
            p.setBrush(ACCENT if done else Qt.NoBrush)
            p.drawEllipse(QPointF(38, y), 9, 9)
            if done:
                pen = QPen(QColor("white"), 2)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawPolyline([QPointF(34, y), QPointF(37, y + 3), QPointF(42, y - 3)])
            f.setWeight(QFont.DemiBold if cur else QFont.Normal)
            p.setFont(f)
            p.setPen(QColor("#FFFFFF") if cur else QColor("#8B91A1") if done else QColor("#5A6072"))
            p.drawText(QRectF(58, y - 12, 150, 24), Qt.AlignLeft | Qt.AlignVCenter, n)
            y += 46


class Window(QWidget):
    def __init__(self, args):
        super().__init__()
        self.mode = "uninstall" if args.uninstall else "update" if args.update else "install"
        self.uninstall = self.mode == "uninstall"
        self.updating = self.mode == "update"
        if args.dir:
            self.target = Path(args.dir)
        else:
            self.target = Path(sys.executable).parent if self.uninstall else default_dir()
        self.worker = None
        self.setWindowTitle(f"{APP} — " + {"uninstall": "удаление", "update": "обновление",
                                            "install": "установка"}[self.mode])
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(880, 560)
        self.phase = 0.0
        QTimer(self, timeout=self._tick, interval=50).start()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        names = {"uninstall": ["Подтверждение", "Удаление", "Готово"],
                 "update": ["Обновление", "Готово"],
                 "install": ["Приветствие", "Папка установки", "Компоненты", "Установка", "Готово"]}[self.mode]
        self.steps = Steps(names, {"uninstall": "Удаление", "update": "Обновление", "install": "Установка"}[self.mode])
        root.addWidget(self.steps)
        right = QVBoxLayout()
        right.setContentsMargins(30, 14, 18, 24)
        top = QHBoxLayout()
        top.addStretch(1)
        b_x = QPushButton("✕")
        b_x.setObjectName("close")
        b_x.setFixedSize(34, 30)
        b_x.setToolTip("Закрыть")
        b_x.clicked.connect(self.close)
        top.addWidget(b_x)
        right.addLayout(top)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 12, 0)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        nav = QHBoxLayout()
        nav.addStretch(1)
        self.b_back = QPushButton("Назад")
        self.b_next = QPushButton("Далее")
        self.b_next.setObjectName("primary")
        self.b_next.setMinimumWidth(160)
        self.b_back.clicked.connect(self._back)
        self.b_next.clicked.connect(self._next)
        nav.addWidget(self.b_back)
        nav.addWidget(self.b_next)
        body.addLayout(nav)
        right.addLayout(body, 1)
        root.addLayout(right, 1)
        {"uninstall": self._build_uninstall, "update": self._build_update,
         "install": self._build_install}[self.mode]()
        self._go(0)
        if self.updating:
            QTimer.singleShot(400, lambda: self._start_install(self.target))

    # ── pages ─────────────────────────────────────────────────────────
    def _page(self, title, sub=""):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        h = QLabel(title)
        h.setObjectName("h1")
        h.setWordWrap(True)
        v.addWidget(h)
        if sub:
            s = QLabel(sub)
            s.setObjectName("muted")
            s.setWordWrap(True)
            v.addWidget(s)
        v.addSpacing(10)
        self.stack.addWidget(w)
        return v

    def _build_install(self):
        v = self._page("Добро пожаловать в LinguaFlow",
                       "Переводчик речи в реальном времени: микрофон и звук компьютера → распознавание "
                       "Whisper → перевод → плавающие субтитры поверх игр, видео и звонков.")
        for t in ("•  Права администратора не нужны: установка только для вашей учётной записи.",
                  f"•  Установщик скачает Python {PY_VER} и компоненты с официальных серверов (python.org, PyPI).",
                  "•  Нужен интернет и 2–5 ГБ свободного места.",
                  "•  Удалить можно в «Параметры → Приложения» или через uninstall.exe в папке программы."):
            lb = QLabel(t)
            lb.setWordWrap(True)
            v.addWidget(lb)
        v.addStretch(1)

        v = self._page("Куда установить?", "Выберите папку. Короткий путь надёжнее: например D:\\LinguaFlow.")
        row = QHBoxLayout()
        self.e_dir = QLineEdit(str(self.target))
        b = QPushButton("Обзор…")
        b.clicked.connect(self._browse)
        row.addWidget(self.e_dir, 1)
        row.addWidget(b)
        v.addLayout(row)
        self.l_space = QLabel("")
        self.l_space.setObjectName("hint")
        v.addWidget(self.l_space)
        self.l_dirwarn = QLabel("")
        self.l_dirwarn.setObjectName("warn")
        self.l_dirwarn.setWordWrap(True)
        v.addWidget(self.l_dirwarn)
        v.addStretch(1)

        v = self._page("Компоненты", "Отметьте, что установить.")
        gpu = has_nvidia()
        self.c_gpu = QCheckBox("Ускорение на видеокарте NVIDIA (CUDA, ~2,5 ГБ)")
        self.c_gpu.setChecked(gpu)
        v.addWidget(self.c_gpu)
        hint = QLabel("Видеокарта NVIDIA найдена: распознавание и перевод будут в 5–10 раз быстрее." if gpu
                      else "Видеокарта NVIDIA не найдена: приложение будет работать на процессоре.")
        hint.setObjectName("hint")
        v.addWidget(hint)
        v.addSpacing(6)
        self.c_models = QCheckBox("Скачать модели сейчас (~1,1 ГБ), чтобы первый запуск был мгновенным")
        self.c_models.setChecked(True)
        self.c_desktop = QCheckBox("Ярлык на рабочем столе")
        self.c_desktop.setChecked(True)
        c_start = QCheckBox("Ярлык в меню «Пуск»")
        c_start.setChecked(True)
        c_start.setEnabled(False)
        for c in (self.c_models, self.c_desktop, c_start):
            v.addWidget(c)
        v.addStretch(1)

        v = self._page("Установка", "Окно можно свернуть: установка продолжится.")
        self.l_status = QLabel("Подготовка…")
        v.addWidget(self.l_status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        v.addWidget(self.bar)
        self.l_pct = QLabel("0%")
        self.l_pct.setObjectName("hint")
        v.addWidget(self.l_pct)
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMaximumBlockCount(400)
        v.addWidget(self.logbox, 1)

        v = self._page("Готово!")
        self.l_done = QLabel("")
        self.l_done.setWordWrap(True)
        v.addWidget(self.l_done)
        v.addSpacing(8)
        self.c_launch = QCheckBox("Запустить LinguaFlow")
        self.c_launch.setChecked(True)
        v.addWidget(self.c_launch)
        v.addStretch(1)

        self.e_dir.textChanged.connect(self._validate_dir)
        self.c_gpu.toggled.connect(self._validate_dir)
        self.c_models.toggled.connect(self._validate_dir)
        self._validate_dir()

    def _build_uninstall(self):
        v = self._page("Удалить LinguaFlow?", f"Папка программы: {self.target}")
        self.c_purge = QCheckBox("Также удалить настройки, историю разговоров и скачанные модели")
        v.addWidget(self.c_purge)
        h = QLabel(f"Они хранятся в {app_data_dir()}")
        h.setObjectName("hint")
        v.addWidget(h)
        v.addStretch(1)
        v = self._page("Удаление…")
        self.l_status = QLabel("")
        v.addWidget(self.l_status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        v.addWidget(self.bar)
        v.addStretch(1)
        v = self._page("LinguaFlow удалён", "Спасибо, что попробовали LinguaFlow.")
        self.l_unerr = QLabel("")
        self.l_unerr.setObjectName("warn")
        self.l_unerr.setWordWrap(True)
        v.addWidget(self.l_unerr)
        v.addStretch(1)

    def _build_update(self):
        v = self._page(f"Обновление LinguaFlow до {VERSION}",
                       "Настройки, история и скачанные модели сохранятся. LinguaFlow запустится сам.")
        self.l_status = QLabel("Подготовка…")
        v.addWidget(self.l_status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        v.addWidget(self.bar)
        self.l_pct = QLabel("0%")
        self.l_pct.setObjectName("hint")
        v.addWidget(self.l_pct)
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMaximumBlockCount(400)
        v.addWidget(self.logbox, 1)
        v = self._page("Готово!")
        self.l_done = QLabel("")
        self.l_done.setWordWrap(True)
        v.addWidget(self.l_done)
        v.addStretch(1)

    # ── navigation ────────────────────────────────────────────────────
    def _go(self, i):
        self.stack.setCurrentIndex(i)
        self.steps.set(i)
        last = self.stack.count() - 1
        if self.updating:
            self.b_back.setVisible(False)
            self.b_next.setText(["Обновление…", "Закрыть"][i])
            self.b_next.setEnabled(i == 1)
        elif self.uninstall:
            self.b_back.setVisible(False)
            self.b_next.setText(["Удалить", "Удаление…", "Закрыть"][i])
            self.b_next.setEnabled(i != 1)
        else:
            self.b_back.setVisible(0 < i < 3)
            self.b_next.setText({2: "Установить", 3: "Установка…", last: "Готово"}.get(i, "Далее"))
            self.b_next.setEnabled(i != 3)
            if i == 1:
                self._validate_dir()

    def _back(self):
        self._go(max(0, self.stack.currentIndex() - 1))

    def _next(self):
        i = self.stack.currentIndex()
        if self.updating:
            self.close()
            return
        if self.uninstall:
            if i == 0:
                self._go(1)
                self._start_uninstall(self.c_purge.isChecked())
            else:
                self.close()
            return
        if i == 1 and not self._validate_dir():
            return
        if i == 2:
            self._go(3)
            self._start_install(Path(self.e_dir.text().strip()))
        elif i == self.stack.count() - 1:
            if self.c_launch.isChecked():
                launch_app(self.target)
            self.close()
        else:
            self._go(i + 1)

    def _browse(self):
        start = self.e_dir.text() or str(default_dir().parent)
        path = QFileDialog.getExistingDirectory(self, "Папка для установки LinguaFlow", start)
        if path:
            p = Path(path)
            if p.name.lower() != APP.lower():
                p = p / APP
            self.e_dir.setText(str(p))

    def _need_gb(self) -> float:
        return 1.2 + (2.5 if self.c_gpu.isChecked() else 0) + (1.1 if self.c_models.isChecked() else 0)

    def _validate_dir(self, *_):
        text = self.e_dir.text().strip()
        ok = bool(text) and Path(text).is_absolute()
        need = self._need_gb()
        free = free_gb(Path(text)) if ok else 0.0
        self.l_space.setText(f"Нужно примерно {need:.1f} ГБ · свободно {free:.1f} ГБ" if ok
                             else "Укажите полный путь, например D:\\LinguaFlow")
        warn = ""
        conflict = foreign_conflict(Path(text)) if ok else ""
        if conflict:
            warn, ok = conflict, False
        elif ok and free < need:
            warn, ok = "Недостаточно места на диске. Выберите другой диск.", False
        elif ok and len(text) > 80:
            warn = "Путь длинный: Windows может не загрузить часть библиотек. Лучше выбрать путь короче."
        elif ok and (Path(text) / MARKER).exists():
            warn = "Здесь уже установлен LinguaFlow: он будет обновлён, настройки и история сохранятся."
        elif ok and Path(text).is_dir() and any(Path(text).iterdir()):
            warn = "Папка не пустая: файлы LinguaFlow будут добавлены в неё."
        self.l_dirwarn.setText(warn)
        if self.stack.currentIndex() == 1:
            self.b_next.setEnabled(ok)
        return ok

    # ── work ──────────────────────────────────────────────────────────
    def _start_install(self, target: Path):
        self.target = target
        self.logbox.clear()
        if self.updating:
            opts = update_options(target)
        else:
            opts = (self.c_gpu.isChecked(), self.c_models.isChecked(), self.c_desktop.isChecked())
        self.worker = InstallWorker(target, *opts)
        self._wire(self.worker)
        self.worker.finished_ok.connect(self._install_done)
        self.worker.start()

    def _start_uninstall(self, purge):
        self.worker = UninstallWorker(self.target, purge)
        self._wire(self.worker)
        self.worker.finished_ok.connect(self._uninstall_done)
        self.worker.start()

    def _wire(self, w):
        def on_progress(p):
            self.bar.setValue(int(p * 1000))
            if hasattr(self, "l_pct"):
                self.l_pct.setText(f"{int(p * 100)}%")
        w.progress.connect(on_progress)
        w.status.connect(self.l_status.setText)
        if hasattr(self, "logbox"):
            w.log.connect(self.logbox.appendPlainText)

    def _install_done(self, ok, err):
        if ok and self.updating:
            self.l_done.setText(f"LinguaFlow обновлён до версии {VERSION}. Запускаю…")
            self._go(1)
            launch_app(self.target)
            QTimer.singleShot(1800, self.close)
            return
        if ok:
            self.l_done.setText(f"LinguaFlow установлен в {self.target}.\n\n"
                                "Ярлык есть в меню «Пуск»" + (" и на рабочем столе." if self.c_desktop.isChecked() else ".")
                                + "\nЗапуск и остановка перевода: Alt+Shift+T.")
            self._go(4)
            return
        self.l_status.setText("Установка не завершена")
        self.logbox.appendPlainText(f"\n{err}\n\nПодробности: {self.target / 'install.log'}")
        self.b_next.setText("Повторить")
        self.b_next.setEnabled(True)
        self.b_next.clicked.disconnect()
        self.b_next.clicked.connect(self._retry)

    def _retry(self):
        self.b_next.clicked.disconnect()
        self.b_next.clicked.connect(self._next)
        self._go(0 if self.updating else 3)
        self._start_install(self.target)

    def _uninstall_done(self, ok, err):
        if not ok:
            self.l_unerr.setText("Не всё удалось удалить: " + err)
        self._go(2)
        if ok and getattr(sys, "frozen", False):
            schedule_self_delete(self.target)

    def closeEvent(self, e):
        if self.worker and self.worker.isRunning():
            if isinstance(self.worker, UninstallWorker):
                e.ignore()
                return
            self.worker.cancel()
            self.worker.wait(8000)
        e.accept()

    # ── look ──────────────────────────────────────────────────────────
    def _tick(self):
        self.phase += 0.05
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 70 and self.windowHandle():
            self.windowHandle().startSystemMove()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 20, 20)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(14, 16, 22))
        g.setColorAt(1, QColor(8, 9, 13))
        p.fillPath(path, g)
        p.save()
        p.setClipPath(path)
        for cx, cy, rad, col, sp in ((0.1, 0.1, 0.5, ACCENT, 1.0), (0.95, 0.9, 0.55, ACCENT2, 0.7)):
            x = r.width() * (cx + 0.04 * math.sin(self.phase * sp))
            y = r.height() * (cy + 0.04 * math.cos(self.phase * sp * 0.8))
            rg = QRadialGradient(QPointF(x, y), r.width() * rad)
            c = QColor(col)
            c.setAlpha(38)
            rg.setColorAt(0, c)
            c.setAlpha(0)
            rg.setColorAt(1, c)
            p.fillRect(r, rg)
        p.fillRect(QRectF(0, 0, 220, r.height()), QColor(255, 255, 255, 6))
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawPath(path)


# ════════════════════════════════════════════════════════════════ entry
def main():
    # never sit inside a folder we may have to replace or delete
    try:
        os.chdir(tempfile.gettempdir())
    except OSError:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--purge", action="store_true")
    ap.add_argument("--dir")
    ap.add_argument("--no-gpu", action="store_true")
    ap.add_argument("--no-models", action="store_true")
    ap.add_argument("--no-desktop", action="store_true")
    args, _ = ap.parse_known_args()

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    check = Path(tempfile.gettempdir()) / "linguaflow_setup_check.svg"
    try:
        check.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18"><path d="M4.5 9.5l3 3 6-7" '
                         'fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" '
                         'stroke-linejoin="round"/></svg>', "utf-8")
        app.setStyleSheet(QSS + "QCheckBox::indicator:checked { image: url(%s); }" % check.as_posix())
    except OSError:
        app.setStyleSheet(QSS)
    ico = resource("linguaflow.ico")
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))

    if args.silent:
        if args.uninstall:
            target = Path(args.dir) if args.dir else Path(sys.executable).parent
            w = UninstallWorker(target, args.purge)
        else:
            target = Path(args.dir) if args.dir else default_dir()
            if args.update:
                w = InstallWorker(target, *update_options(target))
            else:
                w = InstallWorker(target, not args.no_gpu and has_nvidia(), not args.no_models, not args.no_desktop)
        result = {}
        w.finished_ok.connect(lambda ok, err: (result.update(ok=ok, err=err), app.quit()))
        w.start()
        app.exec()
        w.wait()
        if args.uninstall and result.get("ok") and getattr(sys, "frozen", False):
            schedule_self_delete(target)
        sys.exit(0 if result.get("ok") else 1)

    win = Window(args)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
