"""Audio capture worker process.

    python -m app.core.audio_worker list
    python -m app.core.audio_worker mic|system [device name]

PortAudio (PyAudioWPatch) can hit a C assertion and abort the whole process when
Windows reports a broken default device. Running it here keeps LinguaFlow alive:
the parent simply restarts this worker. Assertions go to stderr, no dialog.

stdout protocol: frames of  tag (1 byte) + length (uint32 LE) + payload
  b"I" JSON {"device": name}      sent once the stream is open
  b"A" float32 mono 16 kHz PCM
The worker exits when its stdin closes (parent gone).
"""
from __future__ import annotations

import ctypes
import json
import os
import struct
import sys
import threading


def _harden():
    """No 'Assertion failed' / crash dialogs from this process."""
    try:
        ctypes.cdll.ucrtbase._set_error_mode(1)          # _OUT_TO_STDERR
    except Exception:
        pass
    try:
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    except Exception:
        pass


def _watch_parent():
    def run():
        try:
            sys.stdin.buffer.read()
        finally:
            os._exit(0)
    threading.Thread(target=run, daemon=True).start()


def list_devices(pyaudio) -> dict:
    p = pyaudio.PyAudio()
    out = {"inputs": [], "outputs": []}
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


def find_device(pyaudio, p, kind: str, name: str) -> dict:
    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    if kind == "mic":
        if name:
            for i in range(p.get_device_count()):
                d = p.get_device_info_by_index(i)
                if (d.get("hostApi") == wasapi["index"] and not d.get("isLoopbackDevice")
                        and d.get("maxInputChannels", 0) > 0 and d["name"] == name):
                    return d
        idx = wasapi.get("defaultInputDevice", -1)
        if idx is None or idx < 0 or idx >= p.get_device_count():
            return p.get_default_input_device_info()
        return p.get_device_info_by_index(idx)
    target = name
    if not target:
        spk = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if spk.get("isLoopbackDevice"):
            return spk
        target = spk["name"]
    for lb in p.get_loopback_device_info_generator():
        if target in lb["name"]:
            return lb
    raise RuntimeError(f"loopback-устройство не найдено для «{target}»")


def main() -> int:
    _harden()
    import pyaudiowpatch as pyaudio
    kind = sys.argv[1] if len(sys.argv) > 1 else "list"
    if kind == "list":
        sys.stdout.buffer.write(json.dumps(list_devices(pyaudio), ensure_ascii=False).encode("utf-8"))
        sys.stdout.flush()
        return 0

    from app.core.dsp import StreamResampler

    out = sys.stdout.buffer

    def send(tag: bytes, payload: bytes):
        out.write(tag + struct.pack("<I", len(payload)) + payload)
        out.flush()

    p = pyaudio.PyAudio()
    dev = find_device(pyaudio, p, kind, sys.argv[2] if len(sys.argv) > 2 else "")
    channels = max(1, min(2, int(dev["maxInputChannels"])))
    rate = int(dev["defaultSampleRate"])
    frames = int(rate * 0.03)
    rs = StreamResampler(rate, channels)
    stream = p.open(format=pyaudio.paInt16, channels=channels, rate=rate, input=True,
                    input_device_index=dev["index"], frames_per_buffer=frames)
    send(b"I", json.dumps({"device": dev["name"].replace(" [Loopback]", "")}, ensure_ascii=False).encode("utf-8"))
    _watch_parent()          # start only now: a pending stdin read stalls PortAudio init on Windows
    while True:
        data = stream.read(frames, exception_on_overflow=False)
        x = rs.process(data)
        if x.size:
            send(b"A", x.astype("float32").tobytes())


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        sys.stderr.write(f"{type(e).__name__}: {e}\n")
        sys.exit(2)
