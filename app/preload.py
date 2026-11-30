"""Download the speech and translation models before the first launch.

Used by the installer:  python -m app.preload [whisper-model]
Prints one line per stage so the installer can show progress.
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

from .config import MODELS_DIR  # noqa: E402


def main(model: str = "small") -> int:
    from faster_whisper.utils import download_model
    from huggingface_hub import snapshot_download

    from .core.translator import NLLB_REPO

    print(f"STAGE whisper-{model}", flush=True)
    download_model(model, cache_dir=str(MODELS_DIR))
    print("STAGE nllb", flush=True)
    snapshot_download(NLLB_REPO, cache_dir=str(MODELS_DIR),
                      allow_patterns=["*.bin", "*.json", "*.txt", "*.model"])
    print("STAGE done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "small"))
