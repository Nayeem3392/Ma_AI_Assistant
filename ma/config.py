"""Configuration for Ma AI Assistant. No third-party deps required."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Tiny .env loader (KEY=VALUE lines). Existing env vars win."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class Settings:
    name: str = "Ma"
    user_name: str = ""
    city: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    allow_network: bool = True
    voice_enabled: bool = True
    start_awake: bool = False
    stt_language: str = "en-IN"
    stt_engine: str = "auto"  # auto | whisper | google (MA_STT)
    whisper_model: str = "small.en"  # MA_WHISPER_MODEL: tiny.en/base.en/small.en
    browser: str = "brave"  # brave | chrome | edge | default (MA_BROWSER)
    tts_rate: int = 175
    tts_voice: str = ""
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ma_memory.sqlite3"

    @classmethod
    def from_env(cls, root: Path | None = None) -> "Settings":
        _load_dotenv((root or PROJECT_ROOT) / ".env")
        data = os.environ.get("MA_DATA_DIR", "")
        return cls(
            name=os.environ.get("MA_NAME", "Ma") or "Ma",
            user_name=os.environ.get("MA_USER_NAME", ""),
            city=os.environ.get("MA_CITY", ""),
            gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            allow_network=os.environ.get("MA_OFFLINE", "") not in ("1", "true", "yes"),
            voice_enabled=os.environ.get("MA_VOICE", "1") not in ("0", "false", "no"),
            start_awake=os.environ.get("MA_START_AWAKE", "") in ("1", "true", "yes"),
            stt_language=os.environ.get("MA_STT_LANGUAGE", "en-IN") or "en-IN",
            stt_engine=(os.environ.get("MA_STT", "auto") or "auto").lower(),
            whisper_model=os.environ.get("MA_WHISPER_MODEL", "small.en") or "small.en",
            browser=(os.environ.get("MA_BROWSER", "brave") or "brave").lower(),
            tts_rate=int(os.environ.get("MA_TTS_RATE", "175") or 175),
            tts_voice=os.environ.get("MA_TTS_VOICE", ""),
            data_dir=Path(data) if data else PROJECT_ROOT / "data",
        )
