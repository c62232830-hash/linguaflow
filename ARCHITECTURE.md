# LinguaFlow — архитектура

```
main.py                      точка входа: QApplication, тема, окна, хоткеи
app/
  config.py                  Settings (dataclass) ⇄ %APPDATA%/LinguaFlow/settings.json, пресеты режимов
  languages.py               коды/названия языков, голоса Edge TTS
  core/                      ── логика без виджетов
    events.py                Utterance, Translation — данные между модулями
    audio_capture.py         MicSource / LoopbackSource (WASAPI через PyAudioWPatch), авто-переподключение
    dsp.py                   даунмикс, ресемплинг → 16 kHz, RMS
    segmenter.py             VAD-сегментация речи (адаптивный порог шума, хвост тишины, лимит длины)
    asr.py                   faster-whisper: CUDA → CPU fallback, автоопределение языка
    speakers.py              лёгкая онлайн-кластеризация голосов (спектральные признаки)
    translator.py            бэкенды: Google (бесплатно) / Claude / OpenAI-совместимый (Ollama, LM Studio),
                             контекст, сленг, грамматика, «объясни фразу», ретраи
    tts.py                   Edge TTS → QMediaPlayer, очередь, скорость/голос
    history.py               SQLite-история сессий и реплик, поиск, экспорт
    pipeline.py              оркестратор: источники → сегментер → ASR → перевод (пул) → Qt-сигналы
    hotkeys.py               глобальные хоткеи Win32 RegisterHotKey (без прав администратора)
  ui/
    theme.py                 палитра, генерация QSS из акцентных цветов
    win32.py                 click-through, no-activate — для оверлея поверх игр
    widgets.py               Orb, Waveform, GlowButton, Toggle, ModeSelector, StatChip, TitleBar…
    pages.py                 LivePage, HistoryPage, SettingsPage
    main_window.py           безрамочное стеклянное окно, навигация с анимированными переходами
    overlay.py               плавающие субтитры поверх всех окон
```

## Потоки

| Поток | Что делает |
|---|---|
| PyAudio callback | кладёт сырые кадры в очередь источника, ничего не считает |
| `pump` (pipeline) | каждые 30 мс: ресемплинг, уровни для волны, VAD-сегментация |
| `asr` | одна модель Whisper, очередь фраз (серийно — не делим GPU) |
| пул перевода (4) | сетевые запросы параллельно, ретраи с backoff |
| GUI | только Qt-сигналы (queued) — интерфейс никогда не ждёт |

## Поток данных

```
Mic ─┐                                 ┌─> partial (живой предпросмотр) ─> Overlay
     ├─> Segmenter ─> ASR (whisper) ───┤
Loop ┘   (по источнику)                └─> Utterance ─> Translator ─> Translation ─┬─> Overlay
                                                                                   ├─> LivePage лента
                                                                                   ├─> History (SQLite)
                                                                                   └─> TTS (если включено)
```

Двусторонний перевод: если распознанный язык == языку перевода, фраза переводится
обратно на «мой» язык. Так собеседники могут говорить каждый на своём языке.

Эхо-защита: пока звучит озвучка, захват системного звука игнорируется, чтобы TTS
не переводился повторно.
