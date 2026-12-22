"""Веб-сервер Astra AI: REST API + отдача Mini App / сайта."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import ai
from .config import STATIC_DIR, Settings
from .db import Database
from .filetypes import MAX_FILES_PER_MESSAGE, MAX_FILE_SIZE
from .md import has_code_fence
from .security import (
    generate_token,
    hash_password,
    validate_password,
    validate_username,
    verify_password,
    verify_telegram_init_data,
)
from .uploads import UploadError, save_upload

logger = logging.getLogger("astra.web")

PROMPT_CATEGORIES = ["Программирование", "Тексты", "Бизнес", "Учёба", "Творчество", "Другое"]
SESSION_DAYS = 30


# ───────────────────────────── Pydantic-схемы ─────────────────────────────

class RegisterIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)
    display_name: str = Field(default="", max_length=60)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


class TgAuthIn(BaseModel):
    init_data: str = Field(min_length=1, max_length=8000)


class MeUpdateIn(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=60)
    temperature: Optional[float] = None
    history_limit: Optional[int] = None


class PasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class ChatCreateIn(BaseModel):
    title: Optional[str] = Field(default=None, max_length=100)
    prompt_id: Optional[int] = None


class ChatUpdateIn(BaseModel):
    title: Optional[str] = Field(default=None, max_length=100)
    prompt_id: Optional[int] = None


class PromptIn(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    content: str = Field(min_length=1, max_length=12000)
    category: str = Field(default="Другое", max_length=30)
    is_hidden: bool = False


class PromptUpdateIn(BaseModel):
    title: Optional[str] = Field(default=None, max_length=80)
    description: Optional[str] = Field(default=None, max_length=300)
    content: Optional[str] = Field(default=None, max_length=12000)
    category: Optional[str] = Field(default=None, max_length=30)
    is_hidden: Optional[bool] = None


class ChatMessageIn(BaseModel):
    chat_id: Optional[int] = None
    content: str = Field(default="", max_length=20000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=MAX_FILES_PER_MESSAGE)
    prompt_id: Optional[int] = None


# ───────────────────────────── Сериализация ─────────────────────────────

def user_view(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user.get("display_name") or user["username"],
        "temperature": float(user.get("temperature", 0.8)),
        "history_limit": int(user.get("history_limit", 20)),
        "created_at": user.get("created_at"),
        "via_telegram": bool(user.get("tg_id")),
        "has_password": bool(user.get("password_hash")),
    }


def chat_view(chat: dict[str, Any]) -> dict[str, Any]:
    last = chat.get("last_message") or ""
    return {
        "id": chat["id"],
        "title": chat.get("title") or "Новый чат",
        "prompt_id": chat.get("prompt_id"),
        "prompt_title": chat.get("prompt_title"),
        "created_at": chat.get("created_at"),
        "updated_at": chat.get("updated_at"),
        "message_count": int(chat.get("message_count") or 0),
        "last_message": last[:120],
    }


def message_view(msg: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": msg["id"],
        "role": msg["role"],
        "content": msg.get("content") or "",
        "attachments": msg.get("attachments") or [],
        "model": msg.get("model"),
        "duration_ms": msg.get("duration_ms"),
        "created_at": msg.get("created_at"),
    }


def file_view(rec: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": rec["id"],
        "name": rec["name"],
        "ext": rec.get("ext", ""),
        "size": rec.get("size", 0),
        "kind": rec.get("kind", "text"),
    }


def prompt_view(prompt: dict[str, Any], viewer_id: int) -> dict[str, Any]:
    is_owner = prompt["user_id"] == viewer_id
    content_hidden = bool(prompt.get("is_hidden"))
    visible = is_owner or not content_hidden
    return {
        "id": prompt["id"],
        "title": prompt["title"],
        "description": prompt.get("description") or "",
        "category": prompt.get("category") or "Другое",
        "content": prompt["content"] if visible else None,
        "content_hidden": content_hidden,
        "hidden": not visible,
        "uses": int(prompt.get("uses") or 0),
        "is_owner": is_owner,
        "author": {
            "id": prompt["user_id"],
            "username": prompt.get("author_username") or "",
            "display_name": prompt.get("author_display_name") or prompt.get("author_username") or "",
        },
        "created_at": prompt.get("created_at"),
        "updated_at": prompt.get("updated_at"),
    }


def ndjson(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


# ───────────────────────────── Приложение ─────────────────────────────

def create_app(settings: Settings, db: Database) -> FastAPI:
    app = FastAPI(title="Astra AI", docs_url=None, redoc_url=None, openapi_url=None)

    # ---------- обработчики ошибок ----------
    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": "Проверь введённые данные: некоторые поля пустые или слишком длинные."})

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        if exc.status_code == 404:
            return FileResponse(STATIC_DIR / "index.html")
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    # ---------- auth helpers ----------
    def token_from_request(request: Request) -> str:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return request.cookies.get("astra_session", "")

    def get_current_user(request: Request) -> dict[str, Any]:
        token = token_from_request(request)
        if not token:
            raise HTTPException(status_code=401, detail="Требуется вход")
        user = db.get_session_user(token)
        if not user:
            raise HTTPException(status_code=401, detail="Сессия истекла — войди снова")
        return user

    def issue_session(response: Response, user_id: int) -> str:
        token = generate_token()
        db.create_session(user_id, token, days=SESSION_DAYS)
        response.set_cookie(
            "astra_session",
            token,
            max_age=SESSION_DAYS * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return token

    def auth_payload(user: dict[str, Any], token: str) -> dict[str, Any]:
        return {
            "token": token,
            "user": user_view(user),
            "stats": db.get_user_stats(user["id"]),
            "model": settings.ai_model,
        }

    def require_chat(chat_id: int, user: dict[str, Any]) -> dict[str, Any]:
        chat = db.get_chat(chat_id)
        if not chat or chat["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="Чат не найден")
        return chat

    def require_prompt(prompt_id: int) -> dict[str, Any]:
        prompt = db.get_prompt(prompt_id)
        if not prompt:
            raise HTTPException(status_code=404, detail="Промпт не найден")
        return prompt

    # ---------- публичные ----------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "model": settings.ai_model, "bot_enabled": settings.bot_enabled}

    @app.get("/manifest.webmanifest")
    async def manifest() -> JSONResponse:
        return JSONResponse(
            {
                "name": "Astra AI",
                "short_name": "Astra",
                "description": "Умный ИИ-ассистент: чат, файлы, библиотека промптов",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#070912",
                "theme_color": "#0b0d17",
                "icons": [{"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
            }
        )

    # ---------- регистрация / вход ----------
    @app.post("/api/register")
    async def register(payload: RegisterIn, response: Response) -> dict[str, Any]:
        username = payload.username.strip()
        error = validate_username(username)
        if error:
            raise HTTPException(status_code=400, detail=error)
        error = validate_password(payload.password)
        if error:
            raise HTTPException(status_code=400, detail=error)
        if db.get_user_by_username(username):
            raise HTTPException(status_code=409, detail="Этот ник уже занят — попробуй другой или войди")
        password_hash, salt = hash_password(payload.password)
        display_name = " ".join(payload.display_name.split())[:60] or username
        try:
            user = db.create_user(username=username, display_name=display_name, password_hash=password_hash, salt=salt)
        except Exception:
            raise HTTPException(status_code=409, detail="Этот ник уже занят — попробуй другой или войди")
        token = issue_session(response, user["id"])
        return auth_payload(user, token)

    @app.post("/api/login")
    async def login(payload: LoginIn, response: Response) -> dict[str, Any]:
        username = payload.username.strip()
        user = db.get_user_by_username(username)
        if not user or not verify_password(payload.password, user.get("password_hash", ""), user.get("salt", "")):
            raise HTTPException(status_code=401, detail="Неверный ник или пароль")
        token = issue_session(response, user["id"])
        return auth_payload(user, token)

    @app.post("/api/tg_auth")
    async def tg_auth(payload: TgAuthIn, response: Response) -> dict[str, Any]:
        data = verify_telegram_init_data(payload.init_data, settings.bot_token)
        if not data:
            raise HTTPException(status_code=401, detail="Не удалось подтвердить вход через Telegram")
        tg_user = data.get("user") or {}
        tg_id = tg_user.get("id")
        if not tg_id:
            raise HTTPException(status_code=401, detail="Некорректные данные Telegram")
        user = db.get_user_by_tg(int(tg_id))
        if not user:
            base = (tg_user.get("username") or "").strip()
            if base and not validate_username(base):
                username = base
            else:
                username = f"tg_{tg_id}"
            existing = db.get_user_by_username(username)
            if existing:
                if existing.get("tg_id") == int(tg_id):
                    user = existing
                else:
                    username = f"tg_{tg_id}"
            if not user:
                display = " ".join(x for x in [tg_user.get("first_name"), tg_user.get("last_name")] if x).strip()
                user = db.create_user(
                    username=username,
                    display_name=(display or username)[:60],
                    password_hash="",
                    salt="",
                    tg_id=int(tg_id),
                )
        token = issue_session(response, user["id"])
        return auth_payload(user, token)

    @app.post("/api/logout")
    async def logout(request: Request, response: Response) -> dict[str, Any]:
        token = token_from_request(request)
        if token:
            db.delete_session(token)
        response.delete_cookie("astra_session", path="/")
        return {"ok": True}

    # ---------- профиль ----------
    @app.get("/api/me")
    async def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {
            "user": user_view(user),
            "stats": db.get_user_stats(user["id"]),
            "model": settings.ai_model,
        }

    @app.patch("/api/me")
    async def update_me(payload: MeUpdateIn, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        if payload.display_name is not None:
            fields["display_name"] = " ".join(payload.display_name.split())[:60] or user["username"]
        if payload.temperature is not None:
            fields["temperature"] = round(max(0.0, min(2.0, float(payload.temperature))), 1)
        if payload.history_limit is not None:
            fields["history_limit"] = max(4, min(100, int(payload.history_limit)))
        updated = db.update_user(user["id"], **fields) if fields else user
        return {"user": user_view(updated), "stats": db.get_user_stats(user["id"])}

    @app.post("/api/me/password")
    async def change_password(payload: PasswordIn, request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user.get("tg_id") and not user.get("password_hash"):
            raise HTTPException(status_code=400, detail="Аккаунт создан через Telegram — вход по паролю не настроен")
        if not verify_password(payload.old_password, user.get("password_hash", ""), user.get("salt", "")):
            raise HTTPException(status_code=400, detail="Текущий пароль указан неверно")
        error = validate_password(payload.new_password)
        if error:
            raise HTTPException(status_code=400, detail=error)
        new_hash, new_salt = hash_password(payload.new_password)
        db.update_user(user["id"], password_hash=new_hash, salt=new_salt)
        db.delete_user_sessions(user["id"], keep_token=token_from_request(request))
        return {"ok": True}

    # ---------- чаты ----------
    @app.get("/api/chats")
    async def list_chats(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"chats": [chat_view(c) for c in db.list_chats(user["id"])]}

    @app.post("/api/chats")
    async def create_chat(payload: ChatCreateIn, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        prompt_id: int | None = None
        if payload.prompt_id is not None:
            prompt = require_prompt(payload.prompt_id)
            prompt_id = prompt["id"]
        title = (payload.title or "").strip()[:80] or "Новый чат"
        chat = db.create_chat(user["id"], title, prompt_id)
        if prompt_id is not None:
            db.increment_prompt_uses(prompt_id)
            chat = db.get_chat(chat["id"])  # type: ignore[assignment]
        return {"chat": chat_view(chat)}  # type: ignore[arg-type]

    @app.patch("/api/chats/{chat_id}")
    async def update_chat(chat_id: int, payload: ChatUpdateIn, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        chat = require_chat(chat_id, user)
        fields = payload.model_dump(exclude_unset=True)
        changed = False
        if "title" in fields and fields["title"] is not None:
            title = " ".join(str(fields["title"]).split())[:80]
            if title:
                db.rename_chat(chat_id, title)
                changed = True
        if "prompt_id" in fields:
            if fields["prompt_id"] is None:
                db.set_chat_prompt(chat_id, None)
                changed = True
            else:
                prompt = require_prompt(int(fields["prompt_id"]))
                db.set_chat_prompt(chat_id, prompt["id"])
                db.increment_prompt_uses(prompt["id"])
                changed = True
        if changed:
            chat = db.get_chat(chat_id)  # type: ignore[assignment]
        return {"chat": chat_view(chat)}  # type: ignore[arg-type]

    @app.delete("/api/chats/{chat_id}")
    async def delete_chat(chat_id: int, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        require_chat(chat_id, user)
        db.delete_chat(chat_id)
        return {"ok": True}

    @app.get("/api/chats/{chat_id}/messages")
    async def chat_messages(chat_id: int, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        chat = require_chat(chat_id, user)
        messages = db.list_messages(chat_id)
        return {"chat": chat_view(chat), "messages": [message_view(m) for m in messages]}

    @app.delete("/api/chats/{chat_id}/messages")
    async def clear_chat(chat_id: int, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        require_chat(chat_id, user)
        db.clear_chat_messages(chat_id)
        chat = db.get_chat(chat_id)
        return {"chat": chat_view(chat)}  # type: ignore[arg-type]

    # ---------- файлы ----------
    @app.post("/api/upload")
    async def upload_files(files: list[UploadFile] = File(...), user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=400, detail="Файлы не выбраны")
        if len(files) > MAX_FILES_PER_MESSAGE:
            raise HTTPException(status_code=400, detail=f"Можно прикрепить не больше {MAX_FILES_PER_MESSAGE} файлов за раз")
        uploaded: list[dict[str, Any]] = []
        errors: list[str] = []
        for up in files:
            try:
                data = await up.read(MAX_FILE_SIZE + 1)
                rec = save_upload(db, settings, user["id"], up.filename or "file", data)
                uploaded.append(file_view(rec))
            except UploadError as exc:
                errors.append(exc.message)
            except Exception:
                logger.exception("upload failed")
                errors.append(f"Не удалось сохранить файл «{up.filename}»")
            finally:
                try:
                    await up.close()
                except Exception:
                    pass
        if not uploaded and errors:
            raise HTTPException(status_code=400, detail=" ".join(errors[:3]))
        return {"files": uploaded, "errors": errors}

    # ---------- библиотека промптов ----------
    @app.get("/api/prompts")
    async def list_prompts(q: str = "", mine: int = 0, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        only_mine = user["id"] if mine else None
        rows = db.list_prompts(viewer_id=user["id"], query=q[:100], only_mine=only_mine)
        return {"prompts": [prompt_view(p, user["id"]) for p in rows], "categories": PROMPT_CATEGORIES}

    @app.post("/api/prompts")
    async def create_prompt(payload: PromptIn, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        title = " ".join(payload.title.split())[:80]
        content = payload.content.strip()
        if len(title) < 2:
            raise HTTPException(status_code=400, detail="Название промпта слишком короткое (минимум 2 символа)")
        if len(content) < 5:
            raise HTTPException(status_code=400, detail="Текст промпта слишком короткий (минимум 5 символов)")
        category = (payload.category or "Другое").strip()[:30] or "Другое"
        description = " ".join(payload.description.split())[:300]
        prompt = db.create_prompt(
            user_id=user["id"],
            title=title,
            content=content[:12000],
            description=description,
            category=category,
            is_hidden=bool(payload.is_hidden),
        )
        return {"prompt": prompt_view(prompt, user["id"])}  # type: ignore[arg-type]

    @app.patch("/api/prompts/{prompt_id}")
    async def update_prompt(prompt_id: int, payload: PromptUpdateIn, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        prompt = require_prompt(prompt_id)
        if prompt["user_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="Редактировать промпт может только его автор")
        fields = payload.model_dump(exclude_unset=True)
        updates: dict[str, Any] = {}
        if fields.get("title") is not None:
            title = " ".join(str(fields["title"]).split())[:80]
            if len(title) < 2:
                raise HTTPException(status_code=400, detail="Название промпта слишком короткое")
            updates["title"] = title
        if fields.get("content") is not None:
            content = str(fields["content"]).strip()
            if len(content) < 5:
                raise HTTPException(status_code=400, detail="Текст промпта слишком короткий")
            updates["content"] = content[:12000]
        if fields.get("description") is not None:
            updates["description"] = " ".join(str(fields["description"]).split())[:300]
        if fields.get("category") is not None:
            updates["category"] = (str(fields["category"]).strip()[:30] or "Другое")
        if fields.get("is_hidden") is not None:
            updates["is_hidden"] = bool(fields["is_hidden"])
        updated = db.update_prompt(prompt_id, **updates) if updates else prompt
        return {"prompt": prompt_view(updated, user["id"])}  # type: ignore[arg-type]

    @app.delete("/api/prompts/{prompt_id}")
    async def delete_prompt(prompt_id: int, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        prompt = require_prompt(prompt_id)
        if prompt["user_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="Удалить промпт может только его автор")
        db.delete_prompt(prompt_id)
        return {"ok": True}

    # ---------- чат с ИИ (NDJSON-стрим) ----------
    @app.post("/api/chat/stream")
    async def chat_stream(payload: ChatMessageIn, user: dict[str, Any] = Depends(get_current_user)) -> StreamingResponse:
        content = payload.content.strip()
        attachment_ids = list(dict.fromkeys(payload.attachment_ids))[:MAX_FILES_PER_MESSAGE]
        attachments = db.get_files(attachment_ids, user["id"]) if attachment_ids else []
        if len(attachments) != len(attachment_ids):
            raise HTTPException(status_code=400, detail="Один из прикреплённых файлов не найден — прикрепи его заново")
        if not content and not attachments:
            raise HTTPException(status_code=400, detail="Введи сообщение или прикрепи файл")
        if not content:
            content = "Проанализируй прикреплённые файлы."

        chat: dict[str, Any] | None = None
        if payload.chat_id is not None:
            chat = require_chat(payload.chat_id, user)
        if chat is None:
            chat = db.create_chat(user["id"], ai.make_chat_title(content, attachments))

        first_message = db.count_messages(chat["id"]) == 0
        if first_message and (chat["title"] in ("Новый чат", "") or chat["title"].startswith("Файл:")):
            db.rename_chat(chat["id"], ai.make_chat_title(content, attachments))

        prompt_override: dict[str, Any] | None = None
        if payload.prompt_id is not None:
            prompt_override = require_prompt(payload.prompt_id)
            db.set_chat_prompt(chat["id"], prompt_override["id"])
            db.increment_prompt_uses(prompt_override["id"])
            chat = db.get_chat(chat["id"])  # type: ignore[assignment]

        att_meta = [
            {"id": a["id"], "name": a["name"], "ext": a["ext"], "size": a["size"], "kind": a["kind"]}
            for a in attachments
        ]
        user_msg = db.add_message(chat["id"], "user", content, attachments=att_meta)
        db.touch_chat(chat["id"])
        chat = db.get_chat(chat["id"])  # type: ignore[assignment]

        history = db.get_recent_messages(chat["id"], int(user.get("history_limit") or 20))
        api_messages = ai.build_api_messages(
            db, user, chat, history, user_msg["id"], attachments, settings, prompt_override=prompt_override  # type: ignore[arg-type]
        )
        model = settings.ai_model
        temperature = float(user.get("temperature") if user.get("temperature") is not None else 0.8)
        chat_id = chat["id"]
        started = time.monotonic()

        async def event_generator():
            full = ""
            code_mode = False
            saved = False
            chat_now = db.get_chat(chat_id)
            yield ndjson(
                {
                    "type": "meta",
                    "chat_id": chat_id,
                    "user_message": message_view(user_msg),
                    "chat": chat_view(chat_now),  # type: ignore[arg-type]
                }
            )
            try:
                async for delta in ai.stream_completion(settings, api_messages, temperature=temperature, model=model):
                    full += delta
                    if not code_mode and has_code_fence(full):
                        code_mode = True
                        yield ndjson({"type": "code_mode"})
                    if not code_mode:
                        yield ndjson({"type": "delta", "text": delta})
                if not full.strip():
                    raise ai.AIError("🫥 Модель вернула пустой ответ. Попробуй переформулировать запрос.")
                duration_ms = int((time.monotonic() - started) * 1000)
                assistant_msg = db.add_message(chat_id, "assistant", full, model=model, duration_ms=duration_ms)
                db.touch_chat(chat_id)
                saved = True
                chat_now = db.get_chat(chat_id)
                yield ndjson(
                    {
                        "type": "done",
                        "message": message_view(assistant_msg),
                        "chat": chat_view(chat_now),  # type: ignore[arg-type]
                        "duration_ms": duration_ms,
                        "model": model,
                    }
                )
            except ai.AIError as exc:
                yield ndjson({"type": "error", "message": exc.user_message})
            except (asyncio.CancelledError, GeneratorExit):
                if not saved and full.strip():
                    try:
                        db.add_message(
                            chat_id,
                            "assistant",
                            full,
                            model=model,
                            duration_ms=int((time.monotonic() - started) * 1000),
                        )
                        db.touch_chat(chat_id)
                    except Exception:
                        logger.exception("failed to save partial answer")
                raise
            except Exception:
                logger.exception("chat stream failed")
                yield ndjson({"type": "error", "message": "💥 Внутренняя ошибка сервера при генерации ответа. Попробуй ещё раз."})

        return StreamingResponse(
            event_generator(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ---------- статика ----------
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/favicon.ico")
    async def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app
