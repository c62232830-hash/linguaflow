"""Audio sources: microphone and WASAPI loopback (system sound).

Each source runs PortAudio in its own worker process (app.core.audio_worker)
and reads 16 kHz float32 chunks from it. If the driver misbehaves and the
worker dies (PortAudio can abort on broken devices), the source restarts it
with backoff; LinguaFlow itself keeps running.
"""
from __future__ import annotations

import json
import logging
import queue
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
APP_ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = 0x08000000


def _worker_cmd(*args: str) -> list[str]:
    return [sys.executable, "-X", "utf8", "-m", "app.core.audio_worker", *args]


def list_devices() -> dict[str, list[str]]:
    """Names of input devices and output devices (loopback-capable)."""
    try:
        r = subprocess.run(_worker_cmd("list"), cwd=APP_ROOT, capture_output=True, timeout=15,
                           creationflags=NO_WINDOW)
        if r.returncode == 0 and r.stdout:
            data = json.loads(r.stdout.decode("utf-8"))
            return {"inputs": list(data.get("inputs", [])), "outputs": list(data.get("outputs", []))}
        log.warning("device list failed: %s", r.stderr.decode("utf-8", "replace")[-300:])
    except Exception as e:
        log.warning("device list failed: %s", e)
    return {"inputs": [], "outputs": []}


class AudioSource:
    kind = "base"

    def __init__(self, device_name: str = ""):
        self.device_name = device_name
        self.q: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self.connected = False
        self.device_label = ""
        self.error = ""
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name=f"audio-{self.kind}", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._kill()
        if self._thread:
            self._thread.join(timeout=3)

    def drain(self) -> list[np.ndarray]:
        chunks = []
        try:
            while True:
                chunks.append(self.q.get_nowait())
        except queue.Empty:
            pass
        return chunks

    # ── internals ─────────────────────────────────────────────────────
    def _kill(self):
        p = self._proc
        self.connected = False
        if p and p.poll() is None:
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.kill()
            except Exception:
                pass

    def _push(self, x: np.ndarray):
        try:
            self.q.put_nowait(x)
        except queue.Full:                      # consumer stalled: drop oldest, stay real-time
            try:
                self.q.get_nowait()
            except queue.Empty:
                pass
            self.q.put_nowait(x)

    def _loop(self):
        backoff = 1.0
        while not self._stop.is_set():
            args = [self.kind] + ([self.device_name] if self.device_name else [])
            try:
                self._proc = subprocess.Popen(_worker_cmd(*args), cwd=APP_ROOT, stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                              creationflags=NO_WINDOW)
            except Exception as e:
                self.error = f"не удалось запустить захват звука: {e}"
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 10)
                continue
            out = self._proc.stdout
            started = time.monotonic()
            try:
                while not self._stop.is_set():
                    head = out.read(5)
                    if len(head) < 5:
                        break
                    tag, n = head[:1], struct.unpack("<I", head[1:])[0]
                    payload = out.read(n)
                    if len(payload) < n:
                        break
                    if tag == b"A":
                        self._push(np.frombuffer(payload, dtype=np.float32).copy())
                    elif tag == b"I":
                        self.device_label = json.loads(payload.decode("utf-8")).get("device", "")
                        self.connected, self.error = True, ""
                        backoff = 1.0
                        log.info("%s connected: %s", self.kind, self.device_label)
            except Exception as e:
                log.debug("%s read error: %s", self.kind, e)
            self.connected = False
            if self._stop.is_set():
                break
            err = b""
            try:
                self._proc.kill()
                err = self._proc.stderr.read()[-400:]
            except Exception:
                pass
            lines = err.decode("utf-8", "replace").strip().splitlines()
            self.error = (lines[-1] if lines else "устройство отключилось") + " — переподключение"
            log.warning("%s worker stopped: %s", self.kind, self.error)
            if time.monotonic() - started > 30:
                backoff = 1.0                     # it ran fine for a while: retry fast
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 10)


class MicSource(AudioSource):
    kind = "mic"


class LoopbackSource(AudioSource):
    kind = "system"
