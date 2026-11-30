"""Audio sources: microphone and WASAPI loopback (system sound).

Each source owns its PyAudio instance, pushes resampled 16 kHz float32 chunks
into a queue from the PortAudio callback, and reconnects automatically if the
device disappears (headset unplugged, default device switched, driver reset).
"""
from __future__ import annotations

import logging
import queue
import threading
import time

import numpy as np

from .dsp import StreamResampler

log = logging.getLogger(__name__)

try:
    import pyaudiowpatch as pyaudio
except Exception as e:  # pragma: no cover
    pyaudio = None
    _IMPORT_ERR = e


def _pa():
    if pyaudio is None:
        raise RuntimeError(f"PyAudioWPatch не установлен: {_IMPORT_ERR}")
    return pyaudio.PyAudio()


def list_devices() -> dict[str, list[str]]:
    """Names of input devices and output devices (loopback-capable)."""
    out = {"inputs": [], "outputs": []}
    try:
        p = _pa()
    except Exception:
        return out
    try:
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        for i in range(p.get_device_count()):
            d = p.get_device_info_by_index(i)
            if d.get("hostApi") != wasapi["index"]:
                continue
            if d.get("isLoopbackDevice"):
                out["outputs"].append(d["name"].replace(" [Loopback]", ""))
            elif d.get("maxInputChannels", 0) > 0:
                out["inputs"].append(d["name"])
    finally:
        p.terminate()
    return out


class AudioSource:
    kind = "base"
    CHUNK_MS = 30

    def __init__(self, device_name: str = ""):
        self.device_name = device_name
        self.q: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self.connected = False
        self.device_label = ""
        self.error = ""
        self._p = None
        self._stream = None
        self._rs: StreamResampler | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_data = 0.0

    # -- override -----------------------------------------------------
    def _find_device(self, p) -> dict:
        raise NotImplementedError

    # -- lifecycle ----------------------------------------------------
    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._watchdog, name=f"audio-{self.kind}", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._close()

    def drain(self) -> list[np.ndarray]:
        chunks = []
        try:
            while True:
                chunks.append(self.q.get_nowait())
        except queue.Empty:
            pass
        return chunks

    # -- internals ----------------------------------------------------
    def _callback(self, in_data, frame_count, time_info, status):
        try:
            x = self._rs.process(in_data)
            if x.size:
                try:
                    self.q.put_nowait(x)
                except queue.Full:  # consumer stalled: drop oldest, stay real-time
                    try:
                        self.q.get_nowait()
                    except queue.Empty:
                        pass
                    self.q.put_nowait(x)
            self._last_data = time.monotonic()
        except Exception as e:  # never raise inside PortAudio callback
            log.debug("callback error: %s", e)
        return (None, pyaudio.paContinue)

    def _open(self):
        self._p = _pa()
        dev = self._find_device(self._p)
        channels = max(1, min(2, int(dev["maxInputChannels"])))
        rate = int(dev["defaultSampleRate"])
        self._rs = StreamResampler(rate, channels)
        self._stream = self._p.open(
            format=pyaudio.paInt16, channels=channels, rate=rate, input=True,
            input_device_index=dev["index"],
            frames_per_buffer=int(rate * self.CHUNK_MS / 1000),
            stream_callback=self._callback,
        )
        self._stream.start_stream()
        self.device_label = dev["name"].replace(" [Loopback]", "")
        self.connected = True
        self.error = ""
        self._last_data = time.monotonic()
        log.info("%s connected: %s @ %d Hz x%d", self.kind, self.device_label, rate, channels)

    def _close(self):
        self.connected = False
        try:
            if self._stream is not None:
                self._stream.stop_stream()
                self._stream.close()
        except Exception:
            pass
        try:
            if self._p is not None:
                self._p.terminate()
        except Exception:
            pass
        self._stream = None
        self._p = None

    def _watchdog(self):
        backoff = 1.0
        while not self._stop.is_set():
            if not self.connected:
                try:
                    self._open()
                    backoff = 1.0
                except Exception as e:
                    self.error = str(e)
                    log.warning("%s open failed: %s", self.kind, e)
                    self._close()
                    self._stop.wait(backoff)
                    backoff = min(backoff * 2, 8.0)
                    continue
            # health check
            try:
                active = self._stream is not None and self._stream.is_active()
            except Exception:
                active = False
            if not active:
                self.error = "поток остановлен — переподключение"
                self._close()
                continue
            self._stop.wait(0.5)


class MicSource(AudioSource):
    kind = "mic"

    def _find_device(self, p):
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        if self.device_name:
            for i in range(p.get_device_count()):
                d = p.get_device_info_by_index(i)
                if (d.get("hostApi") == wasapi["index"] and not d.get("isLoopbackDevice")
                        and d.get("maxInputChannels", 0) > 0 and d["name"] == self.device_name):
                    return d
        idx = wasapi.get("defaultInputDevice", -1)
        if idx is None or idx < 0:
            return p.get_default_input_device_info()
        return p.get_device_info_by_index(idx)


class LoopbackSource(AudioSource):
    kind = "system"

    def _find_device(self, p):
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        target = self.device_name
        if not target:
            spk = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if spk.get("isLoopbackDevice"):
                return spk
            target = spk["name"]
        for lb in p.get_loopback_device_info_generator():
            if target in lb["name"]:
                return lb
        raise RuntimeError(f"loopback-устройство не найдено для «{target}»")

    def _watchdog(self):
        # WASAPI loopback delivers no frames while nothing plays: that's not an error.
        super()._watchdog()
