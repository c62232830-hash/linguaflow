"""faster-whisper wrapper: GPU when possible, CPU otherwise, hallucination filter."""
from __future__ import annotations

import logging
import os
import re
import site
import sys
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


def _add_cuda_dll_dirs():
    """pip wheels nvidia-cublas-cu12 / nvidia-cudnn-cu12 ship DLLs that
    CTranslate2 must find before it is imported."""
    if sys.platform != "win32":
        return
    roots = list(site.getsitepackages()) + [site.getusersitepackages()]
    for root in roots:
        nv = Path(root) / "nvidia"
        if not nv.is_dir():
            continue
        for bin_dir in nv.glob("*/bin"):
            try:
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            except OSError:
                pass


_add_cuda_dll_dirs()

# Typical Whisper hallucinations on silence/music.
_JUNK = re.compile(
    r"(субтитр|редактор субтитров|продолжение следует|спасибо за просмотр|подпишитесь|"
    r"thanks? for watching|subscribe|amara\.org|www\.|\.com|♪|\[music\]|\(music\)|"
    r"dimatorzok|ご視聴ありがとう|字幕)", re.I)


def _norm(t: str) -> str:
    return re.sub(r"[\W_]+", " ", t.lower()).strip()


def _dedupe_halves(text: str) -> str:
    """'добрый день … пожалуйста добрый день … пожалуйста' -> one copy."""
    words = text.split()
    n = len(words)
    for k in range(n // 2, 1, -1):
        if n % k == 0 and n // k >= 2:
            chunks = [_norm(" ".join(words[i:i + k])) for i in range(0, n, k)]
            if len(set(chunks)) == 1:
                return " ".join(words[:k])
    return text


def cuda_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class WhisperEngine:
    def __init__(self):
        self.model = None
        self.model_name = ""
        self.device = ""
        self.compute = ""

    def load(self, name: str, device: str = "auto", download_root: str | None = None) -> str:
        from faster_whisper import WhisperModel

        attempts = []
        if device in ("auto", "cuda") and cuda_available():
            attempts += [("cuda", "float16"), ("cuda", "int8_float16")]
        if device in ("auto", "cpu") or not attempts:
            attempts += [("cpu", "int8")]
        last = None
        for dev, ct in attempts:
            try:
                threads = max(2, (os.cpu_count() or 4) // 2)
                m = WhisperModel(name, device=dev, compute_type=ct, cpu_threads=threads,
                                 download_root=download_root)
                # warm-up: forces kernel compilation / catches missing cuDNN now
                list(m.transcribe(np.zeros(16000, np.float32), beam_size=1, language="en")[0])
                self.model, self.model_name, self.device, self.compute = m, name, dev, ct
                log.info("whisper %s on %s/%s", name, dev, ct)
                return f"{dev.upper()} · {ct}"
            except Exception as e:
                last = e
                log.warning("whisper %s on %s/%s failed: %s", name, dev, ct, e)
        raise RuntimeError(f"Не удалось загрузить модель {name}: {last}")

    def detect(self, audio: np.ndarray, candidates: list[str] | None) -> tuple[str, float]:
        """Language detection, optionally restricted to a candidate set."""
        try:
            lang, prob, all_probs = self.model.detect_language(audio)
            if candidates:
                scored = [(p, l) for l, p in all_probs if l in candidates]
                if scored:
                    p, l = max(scored)
                    return l, p
            return lang, prob
        except Exception:
            return "", 0.0

    vad_ok = True   # Silero VAD needs onnxruntime; disabled automatically if it can't load

    def transcribe(self, audio: np.ndarray, language: str | None = None, beam_size: int = 2,
                   prompt: str | None = None, fast: bool = False) -> tuple[str, str, float]:
        audio = np.ascontiguousarray(audio, dtype=np.float32)   # Silero VAD rejects float64
        try:
            return self._transcribe(audio, language, beam_size, prompt, fast, vad=not fast and self.vad_ok)
        except RuntimeError as e:
            if "onnxruntime" in str(e) and self.vad_ok:
                log.warning("Silero VAD unavailable, continuing without it: %s", e)
                WhisperEngine.vad_ok = False
                return self._transcribe(audio, language, beam_size, prompt, fast, vad=False)
            raise

    def _transcribe(self, audio, language, beam_size, prompt, fast, vad):
        segments, info = self.model.transcribe(
            audio,
            language=language,
            beam_size=1 if fast else beam_size,
            vad_filter=vad,
            vad_parameters=dict(min_silence_duration_ms=300),
            condition_on_previous_text=False,
            initial_prompt=None if fast else prompt,
            without_timestamps=True,
            temperature=0.0 if fast else (0.0, 0.2, 0.4),
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
        )
        parts = []
        for s in segments:
            if s.no_speech_prob > 0.7 and s.avg_logprob < -0.8:
                continue
            t = s.text.strip()
            if t and (not parts or _norm(t) != _norm(parts[-1])):   # Whisper sometimes repeats a phrase
                parts.append(t)
        text = _dedupe_halves(" ".join(parts).strip())
        if _JUNK.search(text) or len(re.sub(r"\W", "", text)) < 2:
            text = ""
        return text, info.language, float(info.language_probability)
