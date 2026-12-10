"""Configuration.

Two layers:
  * Infrastructure + secrets come from environment variables / a `.env` file
    (never committed). See `.env.example`.
  * User preferences (quiet hours, notification level, ...) live in the SQLite
    `settings` table so they can be changed from the dashboard or Telegram.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Config:
    home: Path
    db_path: Path
    inbox_dir: Path
    archive_dir: Path
    # LLM (Ollama, local)
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.1:8b"
    ollama_chat_model: str = ""   # optional smaller/faster model for chat replies; "" = use ollama_model
    ollama_num_ctx: int = 8192
    ollama_timeout: float = 300.0
    ollama_num_gpu: int | None = None  # None = Ollama decides; 0 = CPU only
    ai: str = "local"              # "local" (Ollama only), "claude" (Anthropic API, local model as fallback)
    #                                or "both" (all local, plus a second live coach on Claude)
    claude_model: str = "claude-opus-5-5"
    claude_live_model: str = ""    # optional different model for live checks / chat; "" = claude_model
    claude_via: str = "api"        # "api" (ANTHROPIC_API_KEY) or "code" (Claude Code CLI signed in to a Claude plan)
    # Transcription (faster-whisper, local)
    whisper_model: str = "small"
    whisper_device: str = "auto"  # auto | cuda | cpu
    whisper_compute_type: str = "auto"
    whisper_language: str | None = None
    # Telegram
    telegram_token: str = ""
    telegram_chat_id: str = ""  # authorized chat; empty => pairing mode
    telegram_api_base: str = "https://api.telegram.org"
    # Bee
    bee_api_key: str = ""
    bee_api_base: str = ""
    bee_poll_minutes: int = 15
    # Privacy
    encrypt_at_rest: bool = True
    # Dashboard
    host: str = "127.0.0.1"
    port: int = 8765
    dashboard_token: str = ""
    extra: dict = field(default_factory=dict)

    def ensure_dirs(self) -> None:
        for d in (self.home, self.inbox_dir, self.archive_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_config(env_file: str | os.PathLike | None = None, **overrides) -> Config:
    if load_dotenv is not None:
        load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
    e = os.environ.get
    home = Path(e("NEXUS_HOME") or PROJECT_ROOT / "data").expanduser().resolve()
    cfg = Config(
        home=home,
        db_path=Path(e("NEXUS_DB") or home / "nexus.db"),
        inbox_dir=Path(e("NEXUS_INBOX") or home / "inbox"),
        archive_dir=Path(e("NEXUS_ARCHIVE") or home / "archive"),
        ollama_url=e("OLLAMA_URL", "http://127.0.0.1:11434"),
        ollama_model=e("OLLAMA_MODEL", "llama3.1:8b"),
        ollama_chat_model=e("OLLAMA_CHAT_MODEL", ""),
        ai=(e("NEXUS_AI", "local") or "local").strip().lower(),
        claude_model=e("CLAUDE_MODEL", "claude-opus-5-5") or "claude-opus-5-5",
        claude_live_model=e("CLAUDE_LIVE_MODEL", ""),
        claude_via=(e("CLAUDE_VIA", "api") or "api").strip().lower(),
        ollama_num_ctx=int(e("OLLAMA_NUM_CTX", "8192")),
        ollama_timeout=float(e("OLLAMA_TIMEOUT", "300")),
        ollama_num_gpu=int(e("OLLAMA_NUM_GPU")) if e("OLLAMA_NUM_GPU") else None,
        whisper_model=e("WHISPER_MODEL", "small"),
        whisper_device=e("WHISPER_DEVICE", "auto"),
        whisper_compute_type=e("WHISPER_COMPUTE_TYPE", "auto"),
        whisper_language=e("WHISPER_LANGUAGE") or None,
        telegram_token=e("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=e("TELEGRAM_CHAT_ID", ""),
        telegram_api_base=e("TELEGRAM_API_BASE", "https://api.telegram.org"),
        bee_api_key=e("BEE_API_KEY", ""),
        bee_api_base=e("BEE_API_BASE", ""),
        bee_poll_minutes=int(e("BEE_POLL_MINUTES", "15")),
        encrypt_at_rest=_bool(e("NEXUS_ENCRYPT"), True),
        host=e("NEXUS_HOST", "127.0.0.1"),
        port=int(e("NEXUS_PORT", "8765")),
        dashboard_token=e("NEXUS_DASHBOARD_TOKEN", ""),
    )
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


# User-editable preferences and their defaults (stored in the DB).
DEFAULT_SETTINGS: dict[str, str] = {
    "notifications_enabled": "1",
    "min_importance": "3",          # 1-5; analyses below this are not pushed
    "max_per_hour": "4",            # hard cap on proactive messages
    "quiet_start": "22:00",         # local time, held until quiet_end
    "quiet_end": "07:30",
    "detail_level": "full",         # full | brief (brief keeps content off Telegram)
    "daily_summary_enabled": "1",
    "daily_summary_time": "20:30",
    "reminders_enabled": "1",
    "processing_paused": "0",
    "accept_telegram_uploads": "1",
    "verbosity": "normal",          # short | normal | detailed (learned from feedback)
    "tone": "friend",               # friend (casual, blunt, funny) | coach (calmer mentor)
    "humor": "light",               # off | light | playful
    "keep_transcripts_days": "0",
    "keep_audio": "1",              # keep original audio in the archive folder after transcription   # 0 = keep forever; otherwise auto-delete raw transcripts
    "consent_reminder": "1",
    "user_name": "",
    "bee_location": "1",            # use Bee's phone location (stays on the PC) so Nexus knows where you are
    "live_mode": "0",               # 1 = heads-ups while a Bee conversation is still happening
    "live_max_per_hour": "15",
    "checkins_enabled": "1",        # Nexus texts first (morning + when you've gone quiet)
    "checkin_morning": "09:00",
    "checkins_per_day": "3",
    "checkin_gap_hours": "4",
}
