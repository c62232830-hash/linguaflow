"""Language catalogue shared by ASR, translation and TTS."""

# code -> (native name, english name, default Edge TTS voice)
LANGUAGES: dict[str, tuple[str, str, str]] = {
    "en": ("English", "English", "en-US-AriaNeural"),
    "ru": ("Русский", "Russian", "ru-RU-SvetlanaNeural"),
    "uk": ("Українська", "Ukrainian", "uk-UA-PolinaNeural"),
    "de": ("Deutsch", "German", "de-DE-KatjaNeural"),
    "fr": ("Français", "French", "fr-FR-DeniseNeural"),
    "es": ("Español", "Spanish", "es-ES-ElviraNeural"),
    "it": ("Italiano", "Italian", "it-IT-ElsaNeural"),
    "pt": ("Português", "Portuguese", "pt-BR-FranciscaNeural"),
    "pl": ("Polski", "Polish", "pl-PL-ZofiaNeural"),
    "tr": ("Türkçe", "Turkish", "tr-TR-EmelNeural"),
    "ja": ("日本語", "Japanese", "ja-JP-NanamiNeural"),
    "ko": ("한국어", "Korean", "ko-KR-SunHiNeural"),
    "zh": ("中文", "Chinese", "zh-CN-XiaoxiaoNeural"),
    "ar": ("العربية", "Arabic", "ar-SA-ZariyahNeural"),
    "hi": ("हिन्दी", "Hindi", "hi-IN-SwaraNeural"),
    "nl": ("Nederlands", "Dutch", "nl-NL-ColetteNeural"),
    "sv": ("Svenska", "Swedish", "sv-SE-SofieNeural"),
    "cs": ("Čeština", "Czech", "cs-CZ-VlastaNeural"),
    "kk": ("Қазақша", "Kazakh", "kk-KZ-AigulNeural"),
    "vi": ("Tiếng Việt", "Vietnamese", "vi-VN-HoaiMyNeural"),
}

EXTRA_VOICES = {
    "en": ["en-US-GuyNeural", "en-US-JennyNeural", "en-GB-SoniaNeural", "en-GB-RyanNeural"],
    "ru": ["ru-RU-DmitryNeural"],
    "de": ["de-DE-ConradNeural"],
    "fr": ["fr-FR-HenriNeural"],
    "es": ["es-ES-AlvaroNeural"],
    "ja": ["ja-JP-KeitaNeural"],
    "zh": ["zh-CN-YunxiNeural"],
}

AUTO = "auto"


def name(code: str) -> str:
    if code == AUTO:
        return "Auto"
    entry = LANGUAGES.get(code)
    return entry[0] if entry else (code or "—").upper()


def english_name(code: str) -> str:
    entry = LANGUAGES.get(code)
    return entry[1] if entry else code


def voices_for(code: str) -> list[str]:
    base = [LANGUAGES[code][2]] if code in LANGUAGES else []
    return base + EXTRA_VOICES.get(code, [])


def default_voice(code: str) -> str:
    return LANGUAGES.get(code, LANGUAGES["en"])[2]
