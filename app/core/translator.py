"""Translation backends.

* google  — free public endpoint, ~150–300 ms, no context awareness.
* claude  — Anthropic API: context, slang notes, grammar fixes, explanations.
* openai  — any OpenAI-compatible server (Ollama, LM Studio, vLLM, OpenRouter…).

Every backend is wrapped with retries; if an LLM backend fails the phrase is
still delivered through Google so subtitles never stall.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass

import httpx

from ..languages import english_name

log = logging.getLogger(__name__)


@dataclass
class TResult:
    text: str
    notes: str = ""
    corrected: str = ""
    backend: str = ""


SYSTEM_PROMPT = """You are the translation engine inside a live subtitle app. Speech arrives \
from a speech recogniser in short phrases, so it may contain recognition errors, missing \
punctuation, slang, gaming or internet jargon.

Translate the phrase naturally, the way a fluent native speaker would say it in a casual \
conversation — keep tone, profanity level and register. Use the recent conversation for \
context (pronouns, gender, topic), but translate only the new phrase. If a word was clearly \
misrecognised, translate what the speaker most likely said.

Fields:
- translation: the translated phrase only.
- notes: if the phrase contains slang, an idiom, a cultural reference or a gaming term that a \
learner might not understand, explain it in one short sentence in the target language; \
otherwise an empty string.
- corrected: only when asked to correct grammar — the original phrase with grammar fixed, in \
the original language; otherwise an empty string."""

SCHEMA = {
    "type": "object",
    "properties": {
        "translation": {"type": "string"},
        "notes": {"type": "string"},
        "corrected": {"type": "string"},
    },
    "required": ["translation", "notes", "corrected"],
    "additionalProperties": False,
}

EXPLAIN_PROMPT = """Explain the phrase below to someone who speaks {dst}. Answer in {dst}, \
3–5 short sentences: the literal meaning, what the speaker actually means, any slang/idiom, \
and a natural way to reply. Recent conversation for context:
{context}

Phrase ({src}): {text}"""

# Models that accept the server-side refusal fallback parameter.
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1",
                    "claude-sonnet-5-5"}


def _user_prompt(text, src, dst, context, slang, grammar):
    ctx = "\n".join(f"- {c}" for c in context[-8:]) or "(none)"
    asks = []
    if slang:
        asks.append("explain slang in notes when present")
    if grammar:
        asks.append("fill corrected with the grammar-corrected original")
    return (f"Recent conversation:\n{ctx}\n\n"
            f"Translate from {english_name(src) if src else 'the detected language'} "
            f"to {english_name(dst)}. {'; '.join(asks)}.\n\nPhrase: {text}")


class _NoExplain:
    def explain(self, *a, **k):
        raise RuntimeError("Объяснения доступны с бэкендом Claude или локальной LLM (Настройки → Перевод).")


NLLB_REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
NLLB_CODES = {"en": "eng_Latn", "ru": "rus_Cyrl", "uk": "ukr_Cyrl", "de": "deu_Latn", "fr": "fra_Latn",
              "es": "spa_Latn", "it": "ita_Latn", "pt": "por_Latn", "pl": "pol_Latn", "tr": "tur_Latn",
              "ja": "jpn_Jpan", "ko": "kor_Hang", "zh": "zho_Hans", "ar": "arb_Arab", "hi": "hin_Deva",
              "nl": "nld_Latn", "sv": "swe_Latn", "cs": "ces_Latn", "kk": "kaz_Cyrl", "vi": "vie_Latn",
              "be": "bel_Cyrl", "fi": "fin_Latn", "el": "ell_Grek", "he": "heb_Hebr", "id": "ind_Latn",
              "ro": "ron_Latn", "hu": "hun_Latn", "da": "dan_Latn", "no": "nob_Latn", "th": "tha_Thai"}


class NllbBackend(_NoExplain):
    """Offline NLLB-200 on CTranslate2 (shares the CUDA runtime with Whisper).
    Loads in the background; `ready` turns True when usable."""
    name = "local"

    def __init__(self, models_dir: str):
        self.ready = False
        self.error = ""
        self.models_dir = models_dir
        self._lock = threading.Lock()
        threading.Thread(target=self._load, name="nllb-load", daemon=True).start()

    def _load(self):
        try:
            import ctranslate2
            import sentencepiece as spm
            from huggingface_hub import snapshot_download
            path = snapshot_download(NLLB_REPO, cache_dir=self.models_dir,
                                     allow_patterns=["*.bin", "*.json", "*.txt", "*.model"])
            self.sp = spm.SentencePieceProcessor(model_file=os.path.join(path, "sentencepiece.bpe.model"))
            dev = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            try:
                self.tr = ctranslate2.Translator(path, device=dev,
                                                 compute_type="int8_float16" if dev == "cuda" else "int8")
            except Exception:
                self.tr = ctranslate2.Translator(path, device="cpu", compute_type="int8")
            self.ready = True
            self.translate("warm up", "en", "ru")      # first CUDA call is slow: pay it now
            log.info("NLLB ready")
        except Exception as e:
            self.error = str(e)
            log.warning("NLLB load failed: %s", e)

    def translate(self, text, src, dst, context=(), **_) -> TResult:
        if not self.ready:
            raise ConnectionError("локальная модель перевода ещё загружается")
        s, t = NLLB_CODES.get(src), NLLB_CODES.get(dst)
        if not s or not t:
            raise ValueError(f"NLLB: язык {src}->{dst} не поддерживается")
        tokens = self.sp.encode(text, out_type=str) + ["</s>", s]
        with self._lock:
            res = self.tr.translate_batch([tokens], target_prefix=[[t]], beam_size=2,
                                          max_decoding_length=256, repetition_penalty=1.1)
        out = self.sp.decode(res[0].hypotheses[0][1:]).strip()
        out = re.sub(r"\s+([.,!?;:%)\]»…])", r"\1", out)          # "eight ." -> "eight."
        out = re.sub(r"([(\[«])\s+", r"\1", out)
        out = re.sub(r"(\w) '(\w)", r"\1'\2", out)                 # "I 'll" -> "I'll"
        return TResult(out, backend=self.name)


class GoogleBackend(_NoExplain):
    name = "google"
    URL = "https://translate.googleapis.com/translate_a/single"

    def __init__(self):
        self.http = httpx.Client(timeout=httpx.Timeout(5.0, connect=3.0))

    def translate(self, text, src, dst, context=(), **_) -> TResult:
        r = self.http.get(self.URL, params={"client": "gtx", "sl": src or "auto", "tl": dst,
                                            "dt": "t", "q": text})
        r.raise_for_status()
        data = r.json()
        out = "".join(seg[0] for seg in data[0] if seg and seg[0])
        return TResult(out.strip(), backend=self.name)


class MyMemoryBackend(_NoExplain):
    """Official free MyMemory API (anonymous quota ~5000 chars/day)."""
    name = "mymemory"
    URL = "https://api.mymemory.translated.net/get"

    def __init__(self):
        self.http = httpx.Client(timeout=httpx.Timeout(6.0, connect=3.0))

    def translate(self, text, src, dst, context=(), **_) -> TResult:
        if not src:
            raise ValueError("MyMemory требует язык оригинала")
        r = self.http.get(self.URL, params={"q": text[:480], "langpair": f"{src}|{dst}"})
        r.raise_for_status()
        data = r.json()
        if int(data.get("responseStatus", 200)) != 200:
            raise ConnectionError(data.get("responseDetails", "MyMemory error"))
        return TResult(data["responseData"]["translatedText"].strip(), backend=self.name)


class ClaudeBackend:
    name = "claude"

    def __init__(self, model: str, api_key: str = ""):
        import anthropic
        self._anthropic = anthropic
        self.model = model or "claude-opus-5-5"
        # Empty key -> SDK resolves ANTHROPIC_API_KEY / `ant auth login` profile.
        self.client = anthropic.Anthropic(api_key=api_key or None, timeout=20.0, max_retries=2)

    def _create(self, system, user, max_tokens, schema=None):
        kwargs = dict(model=self.model, max_tokens=max_tokens, system=system,
                      messages=[{"role": "user", "content": user}])
        oc = {"effort": "low"}                       # live subtitles: latency first
        if schema:
            oc["format"] = {"type": "json_schema", "schema": schema}
        kwargs["output_config"] = oc
        if self.model in _FALLBACK_MODELS:
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
            resp = self.client.beta.messages.create(**kwargs)
        else:
            resp = self.client.messages.create(**kwargs)
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude отказался переводить эту фразу")
        return "".join(b.text for b in resp.content if b.type == "text").strip()

    def translate(self, text, src, dst, context=(), slang=True, grammar=False) -> TResult:
        raw = self._create(SYSTEM_PROMPT, _user_prompt(text, src, dst, context, slang, grammar),
                           1024, SCHEMA)
        data = json.loads(raw)
        return TResult(data.get("translation", "").strip(), data.get("notes", "").strip(),
                       data.get("corrected", "").strip(), self.name)

    def explain(self, text, src, dst, context=()) -> str:
        prompt = EXPLAIN_PROMPT.format(dst=english_name(dst), src=english_name(src) if src else "?",
                                       text=text, context="\n".join(context[-8:]) or "(none)")
        return self._create("You are a friendly language tutor inside a translation app.", prompt, 2048)


class OpenAICompatBackend:
    name = "openai"

    def __init__(self, base_url: str, model: str, api_key: str = ""):
        self.base = base_url.rstrip("/")
        self.model = model
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.Client(timeout=httpx.Timeout(30.0, connect=3.0), headers=headers)

    def _chat(self, system, user, json_mode):
        body = {"model": self.model, "temperature": 0.2,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        r = self.http.post(f"{self.base}/chat/completions", json=body)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()

    def translate(self, text, src, dst, context=(), slang=True, grammar=False) -> TResult:
        sys = SYSTEM_PROMPT + '\nReply with JSON only: {"translation": "...", "notes": "...", "corrected": "..."}'
        raw = self._chat(sys, _user_prompt(text, src, dst, context, slang, grammar), True)
        try:
            start, end = raw.find("{"), raw.rfind("}")
            data = json.loads(raw[start:end + 1])
        except Exception:
            data = {"translation": raw}
        return TResult(str(data.get("translation", "")).strip(), str(data.get("notes", "")).strip(),
                       str(data.get("corrected", "")).strip(), self.name)

    def explain(self, text, src, dst, context=()) -> str:
        prompt = EXPLAIN_PROMPT.format(dst=english_name(dst), src=english_name(src) if src else "?",
                                       text=text, context="\n".join(context[-8:]) or "(none)")
        return self._chat("You are a friendly language tutor inside a translation app.", prompt, False)


class Translator:
    """Facade used by the pipeline. Thread-safe.

    Fallback chain: chosen backend -> local NLLB -> Google -> MyMemory.
    A backend that hits a rate limit / outage is benched for a while so it
    does not add latency to every phrase."""

    BENCH_S = 300

    def __init__(self, settings):
        from ..config import MODELS_DIR
        self.local = NllbBackend(str(MODELS_DIR))
        self.google = GoogleBackend()
        self.mymemory = MyMemoryBackend()
        self._bench: dict[str, float] = {}
        self.primary = None
        self.configure(settings)

    def configure(self, s):
        self.backend_name = s.backend
        self.slang = s.explain_slang
        self.grammar = s.fix_grammar
        self.primary = None
        self.explainer = None
        self.error = ""
        self._bench.clear()
        try:
            claude = None
            if s.backend == "claude" or os.environ.get("ANTHROPIC_API_KEY") or s.claude_api_key:
                claude = ClaudeBackend(s.claude_model, s.claude_api_key)
            if s.backend == "claude":
                self.primary = claude
            elif s.backend == "openai":
                self.primary = OpenAICompatBackend(s.openai_base_url, s.openai_model, s.openai_api_key)
            elif s.backend == "google":
                self.primary = self.google
            else:
                self.primary = self.local
            self.explainer = self.primary if isinstance(self.primary, (ClaudeBackend, OpenAICompatBackend)) else claude
        except Exception as e:
            self.error = str(e)
            log.warning("translator backend init failed: %s", e)

    def status(self) -> str:
        if self.local.error:
            return f"локальная модель: {self.local.error}"
        return "" if self.local.ready else "локальная модель загружается…"

    def _chain(self):
        seen, out = set(), []
        for b in (self.primary, self.local, self.google, self.mymemory):
            if b is None or b.name in seen:
                continue
            if b is self.local and not self.local.ready:
                continue
            if time.monotonic() < self._bench.get(b.name, 0):
                continue
            seen.add(b.name)
            out.append(b)
        return out or [self.mymemory]

    def translate(self, text, src, dst, context=(), grammar=False) -> TResult:
        if src and src == dst and not (grammar and self.grammar):
            return TResult(text, backend="none")
        last = None
        for b in self._chain():
            for attempt in range(2):
                try:
                    r = b.translate(text, src, dst, list(context), slang=self.slang,
                                    grammar=grammar and self.grammar)
                    if r.text:
                        return r
                    raise ValueError("пустой перевод")
                except Exception as e:
                    last = e
                    log.warning("%s translate failed (%d): %s", b.name, attempt + 1, e)
                    status = getattr(getattr(e, "response", None), "status_code", 0)
                    if status in (401, 403, 429) or isinstance(e, ConnectionError):
                        self._bench[b.name] = time.monotonic() + self.BENCH_S
                        break
                    if isinstance(e, (json.JSONDecodeError, RuntimeError, ValueError)):
                        break
                    time.sleep(0.2)
        raise RuntimeError(f"Перевод недоступен: {last}")

    def explain(self, text, src, dst, context=()) -> str:
        b = self.explainer or self.google
        return b.explain(text, src, dst, list(context))
