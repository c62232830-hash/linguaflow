"""Persistent settings + mode presets."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "LinguaFlow"
APP_VERSION = "1.2.3"
UPDATE_REPO = "c62232830-hash/linguaflow"     # GitHub releases feed
APP_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
APP_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = APP_DIR / "settings.json"
HISTORY_PATH = APP_DIR / "history.sqlite3"
MODELS_DIR = APP_DIR / "models"

MODES = ("gaming", "conversation", "meeting", "video")
MODE_TITLES = {
    "gaming": ("Gaming", "Компактные субтитры поверх игры"),
    "conversation": ("Conversation", "Двусторонний перевод диалога"),
    "meeting": ("Meeting", "Конференции, несколько спикеров"),
    "video": ("Video", "Перевод звука из видео"),
}

# What each mode changes. Anything not listed keeps the user's value.
MODE_PRESETS: dict[str, dict] = {
    "gaming": dict(capture_mic=False, capture_system=True, two_way=False, tts_enabled=False,
                   overlay_compact=True, overlay_show_original=False, overlay_max_lines=2,
                   diarization=False),
    "conversation": dict(capture_mic=True, capture_system=True, two_way=True, tts_enabled=True,
                         overlay_compact=False, overlay_show_original=True, overlay_max_lines=3,
                         diarization=False),
    "meeting": dict(capture_mic=True, capture_system=True, two_way=False, tts_enabled=False,
                    overlay_compact=False, overlay_show_original=True, overlay_max_lines=3,
                    diarization=True),
    "video": dict(capture_mic=False, capture_system=True, two_way=False, tts_enabled=False,
                  overlay_compact=False, overlay_show_original=True, overlay_max_lines=2,
                  diarization=False),
}


@dataclass
class Settings:
    # languages
    source_lang: str = "auto"          # language spoken by others (or auto)
    target_lang: str = "ru"            # my language: I read it, and speak it in two-way mode
    auto_detect: bool = True
    two_way: bool = False

    # mode
    mode: str = "video"

    # audio
    capture_mic: bool = False
    capture_system: bool = True
    mic_device: str = ""               # "" = default
    output_device: str = ""            # loopback of this output, "" = default
    vad_sensitivity: float = 0.5       # 0..1
    silence_ms: int = 550
    max_phrase_s: float = 9.0

    # ASR
    asr_model: str = "small"           # tiny/base/small/medium/large-v3-turbo/large-v3
    asr_device: str = "auto"           # auto/cuda/cpu
    live_partials: bool = True
    beam_size: int = 2

    # translation
    backend: str = "local"             # local (NLLB offline) / google / claude / openai
    claude_model: str = "claude-opus-5-5"
    claude_api_key: str = ""           # empty -> ANTHROPIC_API_KEY / `ant auth login`
    openai_base_url: str = "http://localhost:11434/v1"
    openai_model: str = "qwen2.5:7b"
    openai_api_key: str = ""
    context_size: int = 6
    fix_grammar: bool = False
    explain_slang: bool = True

    # speakers
    diarization: bool = False

    # TTS
    tts_enabled: bool = False
    tts_voice: str = ""                # "" = default for target language
    tts_rate: int = 0                  # percent, -50..+100
    tts_volume: int = 90
    tts_scope: str = "theirs"          # all / mine / theirs
    mute_during_tts: bool = True       # echo guard
    mic_duplex_guard: bool = True      # ignore the mic while the companion speaks (speaker echo)

    # overlay
    overlay_visible: bool = True
    overlay_locked: bool = False       # locked = click-through
    overlay_show_original: bool = True
    overlay_compact: bool = False
    overlay_font: int = 26
    overlay_opacity: float = 0.82
    overlay_width: int = 980
    overlay_max_lines: int = 2
    overlay_x: int = -1
    overlay_y: int = -1
    overlay_screen: str = ""

    # appearance
    accent: str = "#3DA9FF"
    accent2: str = "#9B5CFF"
    window_opacity: float = 0.97
    animations: bool = True

    # hotkeys
    hk_toggle: str = "Alt+Shift+T"
    hk_overlay: str = "Alt+Shift+S"
    hk_lock: str = "Alt+Shift+L"
    hk_mode: str = "Alt+Shift+M"
    hk_explain: str = "Alt+Shift+E"

    history_enabled: bool = True
    auto_update: bool = True           # check GitHub releases on start and every 6 h
    skipped_version: str = ""
    win_geometry: list = field(default_factory=list)

    # ---------------------------------------------------------------
    @classmethod
    def load(cls) -> "Settings":
        s = cls()
        if SETTINGS_PATH.exists():
            try:
                data = json.loads(SETTINGS_PATH.read_text("utf-8"))
                known = {f.name for f in fields(cls)}
                for k, v in data.items():
                    if k in known:
                        setattr(s, k, v)
            except Exception:  # corrupt file -> defaults, keep a backup
                SETTINGS_PATH.replace(SETTINGS_PATH.with_suffix(".bad.json"))
        if s.mode not in MODES:
            s.mode = "video"
        return s

    def save(self) -> None:
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(SETTINGS_PATH)

    def apply_mode(self, mode: str) -> None:
        self.mode = mode
        for k, v in MODE_PRESETS.get(mode, {}).items():
            setattr(self, k, v)
