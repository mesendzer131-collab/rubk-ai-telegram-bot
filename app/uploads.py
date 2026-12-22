"""Сохранение загруженных файлов (общее для веб-версии и Telegram-бота)."""
from __future__ import annotations

import uuid

from .config import Settings
from .db import Database
from .filetypes import MAX_FILE_SIZE, file_ext, file_kind, human_size, safe_filename


class UploadError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def decode_text(data: bytes) -> str | None:
    """Пытается декодировать байты как текст. Возвращает None для бинарных данных."""
    if not data:
        return ""
    sample = data[:8192]
    if b"\x00" in sample:
        return None
    for encoding in ("utf-8-sig", "utf-8", "cp1251", "koi8-r", "latin-1"):
        try:
            text = data.decode(encoding)
            # отсекаем явный мусор из управляющих символов
            bad = sum(1 for ch in text[:4000] if ord(ch) < 9 or (13 < ord(ch) < 32))
            if bad > max(3, len(text[:4000]) // 50):
                continue
            return text.replace("\r\n", "\n").replace("\r", "\n")
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def save_upload(db: Database, settings: Settings, user_id: int, raw_name: str, data: bytes) -> dict:
    """Проверяет и сохраняет файл, возвращает запись из БД."""
    name = safe_filename(raw_name or "file")
    ext = file_ext(name)
    kind = file_kind(ext)
    if kind is None:
        shown = f".{ext}" if ext else "без расширения"
        raise UploadError(f"Файл «{name}» ({shown}) не поддерживается. Можно отправлять код, тексты и изображения.")
    if len(data) == 0:
        raise UploadError(f"Файл «{name}» пустой.")
    if len(data) > MAX_FILE_SIZE:
        limit = human_size(MAX_FILE_SIZE)
        raise UploadError(f"Файл «{name}» больше {limit}.")

    text_content: str | None = None
    if kind == "text":
        text_content = decode_text(data)
        if text_content is None:
            raise UploadError(f"Файл «{name}» похож на бинарный — не удалось прочитать его как текст.")

    file_id = uuid.uuid4().hex
    stored_name = f"{file_id}.{ext}" if ext else file_id
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    (settings.uploads_dir / stored_name).write_bytes(data)

    return db.add_file(
        file_id=file_id,
        user_id=user_id,
        name=name,
        ext=ext,
        size=len(data),
        kind=kind,
        path=stored_name,
        text_content=text_content,
    )
