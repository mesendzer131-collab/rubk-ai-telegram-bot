"""Загрузка настроек из .env и переменных окружения."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_BASE_URL = "https://api-a6api.asia/v1"
DEFAULT_MODEL = "gpt-6.2-sol"


def load_dotenv(path: Path) -> None:
    """Простой загрузчик .env (без внешних зависимостей)."""
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="utf-8-sig")
    except Exception:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return default


@dataclass
class Settings:
    bot_token: str
    ai_api_key: str
    ai_base_url: str
    ai_model: str
    host: str
    port: int
    webapp_url: str
    data_dir: Path
    root_dir: Path = ROOT_DIR

    @property
    def db_path(self) -> Path:
        return self.data_dir / "astra.db"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def bot_enabled(self) -> bool:
        token = self.bot_token.strip()
        return bool(token) and ":" in token and "your_botfather_token" not in token

    @property
    def local_url(self) -> str:
        host = "localhost" if self.host in ("0.0.0.0", "::") else self.host
        return f"http://{host}:{self.port}"


def load_settings() -> Settings:
    load_dotenv(ROOT_DIR / ".env")

    base_url = (_env("AI_BASE_URL", "RUBK_BASE_URL", "BASE_URL", default=DEFAULT_BASE_URL)).rstrip("/")
    model = _env("AI_MODEL", "AI_MODEL_NAME", "MODEL", default=DEFAULT_MODEL)
    api_key = _env("AI_API_KEY", "RUBK_API_KEY", "OPENAI_API_KEY")
    bot_token = _env("BOT_TOKEN", "TELEGRAM_BOT_TOKEN")

    try:
        port = int(_env("PORT", default="8080"))
    except ValueError:
        port = 8080

    data_dir_raw = _env("DATA_DIR", default=str(ROOT_DIR / "data"))
    data_dir = Path(data_dir_raw)
    if not data_dir.is_absolute():
        data_dir = ROOT_DIR / data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "uploads").mkdir(parents=True, exist_ok=True)

    webapp_url = _env("WEBAPP_URL", "PUBLIC_URL").rstrip("/")

    return Settings(
        bot_token=bot_token,
        ai_api_key=api_key,
        ai_base_url=base_url,
        ai_model=model,
        host=_env("HOST", default="0.0.0.0"),
        port=port,
        webapp_url=webapp_url,
        data_dir=data_dir,
    )
