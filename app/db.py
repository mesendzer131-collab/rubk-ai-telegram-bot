"""SQLite-хранилище данных Astra AI (пользователи, чаты, сообщения, промпты, файлы)."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL DEFAULT '',
    salt TEXT NOT NULL DEFAULT '',
    tg_id INTEGER UNIQUE,
    temperature REAL NOT NULL DEFAULT 0.8,
    history_limit INTEGER NOT NULL DEFAULT 20,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Другое',
    is_hidden INTEGER NOT NULL DEFAULT 0,
    uses INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Новый чат',
    prompt_id INTEGER REFERENCES prompts(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments TEXT NOT NULL DEFAULT '[]',
    model TEXT,
    duration_ms INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    ext TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'text',
    path TEXT NOT NULL DEFAULT '',
    text_content TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_files (
    user_id INTEGER NOT NULL,
    file_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, file_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, id);
CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_prompts_user ON prompts(user_id);
CREATE INDEX IF NOT EXISTS idx_files_user ON files(user_id);
"""

ALLOWED_USER_FIELDS = {"display_name", "temperature", "history_limit", "password_hash", "salt", "tg_id"}
ALLOWED_PROMPT_FIELDS = {"title", "description", "content", "category", "is_hidden"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _rows(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except Exception:
                pass

    def _init_schema(self) -> None:
        with self._lock, self.conn:
            self.conn.executescript(SCHEMA)

    # ───────────────────────────── Пользователи ─────────────────────────────

    def create_user(
        self,
        username: str,
        display_name: str = "",
        password_hash: str = "",
        salt: str = "",
        tg_id: int | None = None,
    ) -> dict[str, Any]:
        created = now_iso()
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO users (username, display_name, password_hash, salt, tg_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (username, display_name or username, password_hash, salt, tg_id, created),
            )
            user_id = cur.lastrowid
        return self.get_user(user_id)  # type: ignore[return-value]

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        with self._lock:
            return _row(self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self._lock:
            return _row(self.conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone())

    def get_user_by_tg(self, tg_id: int) -> dict[str, Any] | None:
        with self._lock:
            return _row(self.conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)).fetchone())

    def update_user(self, user_id: int, **fields: Any) -> dict[str, Any] | None:
        updates = {k: v for k, v in fields.items() if k in ALLOWED_USER_FIELDS}
        if not updates:
            return self.get_user(user_id)
        sets = ", ".join(f"{k} = ?" for k in updates)
        with self._lock, self.conn:
            self.conn.execute(f"UPDATE users SET {sets} WHERE id = ?", (*updates.values(), user_id))
        return self.get_user(user_id)

    # ───────────────────────────── Сессии ─────────────────────────────

    def create_session(self, user_id: int, token: str, days: int = 30) -> None:
        created = datetime.now(timezone.utc)
        expires = created + timedelta(days=days)
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token, user_id, created.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds")),
            )

    def get_session_user(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT u.*, s.expires_at AS _expires_at FROM sessions s "
                "JOIN users u ON u.id = s.user_id WHERE s.token = ?",
                (token,),
            ).fetchone()
            if row is None:
                return None
            data = dict(row)
            expires_at = data.pop("_expires_at", "")
            try:
                if datetime.fromisoformat(expires_at) < datetime.now(timezone.utc):
                    with self.conn:
                        self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                    return None
            except Exception:
                pass
            return data

    def delete_session(self, token: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def delete_user_sessions(self, user_id: int, keep_token: str | None = None) -> None:
        with self._lock, self.conn:
            if keep_token:
                self.conn.execute("DELETE FROM sessions WHERE user_id = ? AND token != ?", (user_id, keep_token))
            else:
                self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def get_user_stats(self, user_id: int) -> dict[str, int]:
        with self._lock:
            chats = self.conn.execute("SELECT COUNT(*) FROM chats WHERE user_id = ?", (user_id,)).fetchone()[0]
            messages = self.conn.execute(
                "SELECT COUNT(*) FROM messages m JOIN chats c ON c.id = m.chat_id WHERE c.user_id = ?",
                (user_id,),
            ).fetchone()[0]
            prompts = self.conn.execute("SELECT COUNT(*) FROM prompts WHERE user_id = ?", (user_id,)).fetchone()[0]
            files = self.conn.execute("SELECT COUNT(*) FROM files WHERE user_id = ?", (user_id,)).fetchone()[0]
        return {"chats": chats, "messages": messages, "prompts": prompts, "files": files}

    # ───────────────────────────── Чаты ─────────────────────────────

    _CHAT_SELECT = (
        "SELECT c.*, p.title AS prompt_title, "
        "(SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id) AS message_count, "
        "(SELECT m.content FROM messages m WHERE m.chat_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message "
        "FROM chats c LEFT JOIN prompts p ON p.id = c.prompt_id "
    )

    def create_chat(self, user_id: int, title: str = "Новый чат", prompt_id: int | None = None) -> dict[str, Any]:
        now = now_iso()
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO chats (user_id, title, prompt_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, title or "Новый чат", prompt_id, now, now),
            )
            chat_id = cur.lastrowid
        return self.get_chat(chat_id)  # type: ignore[return-value]

    def get_chat(self, chat_id: int) -> dict[str, Any] | None:
        with self._lock:
            return _row(self.conn.execute(self._CHAT_SELECT + "WHERE c.id = ?", (chat_id,)).fetchone())

    def list_chats(self, user_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                self._CHAT_SELECT + "WHERE c.user_id = ? ORDER BY c.updated_at DESC, c.id DESC",
                (user_id,),
            ).fetchall()
        return _rows(rows)

    def rename_chat(self, chat_id: int, title: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat_id))

    def set_chat_prompt(self, chat_id: int, prompt_id: int | None) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE chats SET prompt_id = ?, updated_at = ? WHERE id = ?", (prompt_id, now_iso(), chat_id))

    def touch_chat(self, chat_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now_iso(), chat_id))

    def delete_chat(self, chat_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))

    # ───────────────────────────── Сообщения ─────────────────────────────

    @staticmethod
    def _message_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        try:
            data["attachments"] = json.loads(data.get("attachments") or "[]")
        except Exception:
            data["attachments"] = []
        return data

    def add_message(
        self,
        chat_id: int,
        role: str,
        content: str,
        attachments: list[dict[str, Any]] | None = None,
        model: str | None = None,
        duration_ms: int | None = None,
    ) -> dict[str, Any]:
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO messages (chat_id, role, content, attachments, model, duration_ms, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chat_id, role, content, json.dumps(attachments or [], ensure_ascii=False), model, duration_ms, now_iso()),
            )
            msg_id = cur.lastrowid
            row = self.conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return self._message_dict(row)  # type: ignore[return-value]

    def list_messages(self, chat_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM messages WHERE chat_id = ? ORDER BY id ASC", (chat_id,)).fetchall()
        return [self._message_dict(r) for r in rows]  # type: ignore[misc]

    def get_recent_messages(self, chat_id: int, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit or 20), 200))
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM (SELECT * FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (chat_id, limit),
            ).fetchall()
        return [self._message_dict(r) for r in rows]  # type: ignore[misc]

    def count_messages(self, chat_id: int) -> int:
        with self._lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM messages WHERE chat_id = ?", (chat_id,)).fetchone()[0])

    def clear_chat_messages(self, chat_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))

    # ───────────────────────────── Промпты ─────────────────────────────

    _PROMPT_SELECT = (
        "SELECT p.*, u.username AS author_username, u.display_name AS author_display_name "
        "FROM prompts p JOIN users u ON u.id = p.user_id "
    )

    def create_prompt(
        self,
        user_id: int,
        title: str,
        content: str,
        description: str = "",
        category: str = "Другое",
        is_hidden: bool = False,
    ) -> dict[str, Any]:
        now = now_iso()
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO prompts (user_id, title, description, content, category, is_hidden, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, title, description, content, category, 1 if is_hidden else 0, now, now),
            )
            prompt_id = cur.lastrowid
        return self.get_prompt(prompt_id)  # type: ignore[return-value]

    def get_prompt(self, prompt_id: int) -> dict[str, Any] | None:
        with self._lock:
            return _row(self.conn.execute(self._PROMPT_SELECT + "WHERE p.id = ?", (prompt_id,)).fetchone())

    def list_prompts(self, viewer_id: int | None = None, query: str = "", only_mine: int | None = None) -> list[dict[str, Any]]:
        sql = self._PROMPT_SELECT
        clauses: list[str] = []
        params: list[Any] = []
        if only_mine is not None:
            clauses.append("p.user_id = ?")
            params.append(only_mine)
        q = (query or "").strip()
        if q:
            like = f"%{q}%"
            clauses.append("(p.title LIKE ? OR p.description LIKE ? OR p.category LIKE ? OR u.username LIKE ?)")
            params.extend([like, like, like, like])
        if clauses:
            sql += "WHERE " + " AND ".join(clauses) + " "
        sql += "ORDER BY p.uses DESC, p.id DESC"
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return _rows(rows)

    def update_prompt(self, prompt_id: int, **fields: Any) -> dict[str, Any] | None:
        updates = {k: v for k, v in fields.items() if k in ALLOWED_PROMPT_FIELDS}
        if "is_hidden" in updates:
            updates["is_hidden"] = 1 if updates["is_hidden"] else 0
        if updates:
            updates["updated_at"] = now_iso()
            sets = ", ".join(f"{k} = ?" for k in updates)
            with self._lock, self.conn:
                self.conn.execute(f"UPDATE prompts SET {sets} WHERE id = ?", (*updates.values(), prompt_id))
        return self.get_prompt(prompt_id)

    def delete_prompt(self, prompt_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE chats SET prompt_id = NULL WHERE prompt_id = ?", (prompt_id,))
            self.conn.execute("DELETE FROM prompts WHERE id = ?", (prompt_id,))

    def increment_prompt_uses(self, prompt_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE prompts SET uses = uses + 1 WHERE id = ?", (prompt_id,))

    # ───────────────────────────── Файлы ─────────────────────────────

    def add_file(
        self,
        file_id: str,
        user_id: int,
        name: str,
        ext: str,
        size: int,
        kind: str,
        path: str,
        text_content: str | None,
    ) -> dict[str, Any]:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO files (id, user_id, name, ext, size, kind, path, text_content, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (file_id, user_id, name, ext, size, kind, path, text_content, now_iso()),
            )
        return self.get_file(file_id)  # type: ignore[return-value]

    def get_file(self, file_id: str) -> dict[str, Any] | None:
        with self._lock:
            return _row(self.conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone())

    def get_files(self, file_ids: list[str], user_id: int) -> list[dict[str, Any]]:
        if not file_ids:
            return []
        found: dict[str, dict[str, Any]] = {}
        with self._lock:
            for file_id in file_ids:
                row = self.conn.execute("SELECT * FROM files WHERE id = ? AND user_id = ?", (file_id, user_id)).fetchone()
                if row is not None:
                    found[file_id] = dict(row)
        return [found[fid] for fid in file_ids if fid in found]

    def add_pending(self, user_id: int, file_id: str) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO pending_files (user_id, file_id, created_at) VALUES (?, ?, ?)",
                (user_id, file_id, now_iso()),
            )

    def get_pending_files(self, user_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT f.* FROM pending_files pf JOIN files f ON f.id = pf.file_id "
                "WHERE pf.user_id = ? ORDER BY pf.created_at ASC, f.created_at ASC",
                (user_id,),
            ).fetchall()
        return _rows(rows)

    def remove_pending(self, user_id: int, file_id: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM pending_files WHERE user_id = ? AND file_id = ?", (user_id, file_id))

    def clear_pending(self, user_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM pending_files WHERE user_id = ?", (user_id,))
