"""Хеширование паролей, токены сессий и проверка Telegram WebApp initData."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse

PBKDF2_ITERATIONS = 200_000

USERNAME_RE = re.compile(r"^[^\W_][\w.\-]{2,31}$", re.UNICODE)


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt_bytes = bytes.fromhex(salt) if salt else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS)
    return digest.hex(), salt_bytes.hex()


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    if not password_hash or not salt:
        return False
    try:
        calc, _ = hash_password(password, salt)
        return hmac.compare_digest(calc, password_hash)
    except Exception:
        return False


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def validate_username(username: str) -> str | None:
    username = (username or "").strip()
    if not username:
        return "Введите ник"
    if not USERNAME_RE.fullmatch(username):
        return "Ник: 3–32 символа, буквы, цифры, «_», «.», «-»; должен начинаться с буквы или цифры"
    return None


def validate_password(password: str) -> str | None:
    if not password or len(password) < 6:
        return "Пароль должен быть не короче 6 символов"
    if len(password) > 128:
        return "Пароль слишком длинный"
    return None


def verify_telegram_init_data(init_data: str, bot_token: str, max_age: int = 86400) -> dict | None:
    """Проверяет подпись initData из Telegram Mini App. Возвращает данные или None."""
    if not init_data or not bot_token:
        return None
    try:
        data = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None
    received_hash = data.pop("hash", None)
    if not received_hash or "user" not in data:
        return None
    check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received_hash):
        return None
    try:
        auth_date = int(data.get("auth_date", "0"))
    except (TypeError, ValueError):
        return None
    if max_age and time.time() - auth_date > max_age:
        return None
    try:
        data["user"] = json.loads(data.get("user", "{}"))
    except Exception:
        return None
    return data
