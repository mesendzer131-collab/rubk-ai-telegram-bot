"""Telegram-бот Astra AI на aiogram 3."""
from __future__ import annotations

import asyncio
import html
import io
import logging
import re
import time
from contextlib import suppress

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from . import ai
from .config import Settings
from .db import Database
from .filetypes import (
    ALLOWED_EXTS,
    MAX_FILES_PER_MESSAGE,
    MAX_FILE_SIZE,
    file_ext,
    file_name_for_lang,
    human_size,
)
from .md import extract_code_blocks, has_code_fence, markdown_to_telegram_html, split_markdown_for_telegram
from .uploads import UploadError, save_upload
from .security import validate_username

logger = logging.getLogger("astra.bot")

BTN_NEW = "💬 Новый чат"
BTN_PROMPTS = "📚 Промпты"
BTN_SETTINGS = "⚙️ Настройки"
BTN_HELP = "❓ Помощь"

KNOWN_COMMANDS = {"start", "help", "menu", "new", "reset", "prompts", "addprompt", "settings", "stats", "cancel", "mini"}
PAGE_SIZE = 6
PROMPT_CATEGORY = "Другое"

private = F.chat.type == "private"


class PromptForm(StatesGroup):
    title = State()
    content = State()
    visibility = State()


# ───────────────────────────── Вспомогательные функции ─────────────────────────────

def ensure_user(db: Database, tg_user) -> dict:
    user = db.get_user_by_tg(tg_user.id)
    if user:
        return user
    base = (tg_user.username or "").strip()
    username = base if base and not validate_username(base) and not db.get_user_by_username(base) else f"tg_{tg_user.id}"
    display = " ".join(p for p in [tg_user.first_name, tg_user.last_name] if p).strip() or username
    try:
        return db.create_user(
            username=username,
            display_name=display[:60],
            password_hash="",
            salt="",
            tg_id=tg_user.id,
        )
    except Exception:
        existing = db.get_user_by_tg(tg_user.id)
        if existing:
            return existing
        raise


def get_current_chat(db: Database, user: dict) -> dict:
    chats = db.list_chats(user["id"])
    if chats:
        chat = db.get_chat(chats[0]["id"])
        if chat:
            return chat
    return db.create_chat(user["id"], "Новый чат")


def main_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_NEW), KeyboardButton(text=BTN_PROMPTS)],
            [KeyboardButton(text=BTN_SETTINGS), KeyboardButton(text=BTN_HELP)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Напиши сообщение или прикрепи файл…",
    )


def home_inline_kb(settings: Settings) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="💬 Начать диалог", callback_data="menu:new"),
            InlineKeyboardButton(text="📚 Промпты", callback_data="p:list:0"),
        ],
        [
            InlineKeyboardButton(text="📎 Файлы для ИИ", callback_data="menu:files"),
            InlineKeyboardButton(text="⚙️ Настройки", callback_data="set:show"),
        ],
    ]
    webapp = (settings.webapp_url or "").strip()
    if webapp.startswith("https://"):
        rows.append([InlineKeyboardButton(text="✨ Открыть Mini App", web_app=WebAppInfo(url=webapp))])
    elif webapp.startswith("http://"):
        rows.append([InlineKeyboardButton(text="🌐 Открыть веб-версию", url=webapp)])
    else:
        rows.append([InlineKeyboardButton(text="🌐 Веб-версия (localhost)", url=settings.local_url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def home_text(settings: Settings, user: dict) -> str:
    name = html.escape(user.get("display_name") or user.get("username") or "друг")
    return (
        "✨ <b>Astra AI</b> — твой умный ИИ-ассистент\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Привет, <b>{name}</b>! Чем займёмся?\n\n"
        "💬 <b>Чат</b> — просто напиши вопрос, я помню контекст\n"
        "📎 <b>Файлы</b> — прикрепи <code>.py</code>, <code>.txt</code>, <code>.html</code>, <code>.css</code>, <code>.js</code>, <code>.json</code> и другие — разберу содержимое\n"
        "📚 <b>Промпты</b> — своя библиотека: делись промптами, скрывая текст от других\n"
        "💻 <b>Код</b> — ответы с блоками кода приходят целиком (без стриминга) и отдельными файлами\n"
        "✨ <b>Mini App</b> — тот же чат в красивом веб-интерфейсе\n\n"
        f"🧠 Модель: <code>{html.escape(settings.ai_model)}</code>\n"
        "<i>Выбери действие кнопками ниже или просто напиши сообщение 👇</i>"
    )


def files_help_text() -> str:
    exts = " ".join(f"<code>.{e}</code>" for e in ("py", "txt", "html", "css", "js", "ts", "json", "md", "xml", "yaml", "sql", "c", "cpp", "java", "go", "rs", "php", "sh"))
    return (
        "📎 <b>Как отправить файлы ИИ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "Просто отправь мне документ или фото — я прикреплю его к следующему сообщению. "
        "Затем напиши задание, например:\n"
        "• «Найди ошибки в коде»\n"
        "• «Улучши дизайн страницы»\n"
        "• «Объясни, что делает этот скрипт»\n\n"
        f"<b>Поддерживаются:</b> {exts} и многие другие, а также изображения "
        "<code>.png</code> <code>.jpg</code> <code>.webp</code>.\n"
        f"<b>Лимиты:</b> до {human_size(MAX_FILE_SIZE)} на файл, до {MAX_FILES_PER_MESSAGE} файлов на сообщение."
    )


def help_text(settings: Settings) -> str:
    return (
        "❓ <b>Помощь по Astra AI</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "<b>Команды:</b>\n"
        "/start — главное меню\n"
        "/new — начать новый чат\n"
        "/prompts [запрос] — библиотека промптов (можно искать по названию)\n"
        "/addprompt — добавить свой промпт\n"
        "/settings — креативность и память\n"
        "/stats — статистика\n"
        "/cancel — отменить текущее действие\n\n"
        "<b>Как это работает:</b>\n"
        "• 💬 Напиши вопрос — отвечу с учётом истории диалога.\n"
        "• 📎 Отправь файл (код, текст, изображение), затем задание к нему.\n"
        "• 📚 В библиотеке можно применить любой промпт. Если автор скрыл текст — "
        "ты увидишь только название и описание, но применить промпт всё равно сможешь.\n"
        "• 💻 Если в ответе есть блок кода, сообщение не стримится: оно приходит целиком, "
        "а каждый блок кода дополнительно отправляется файлом.\n"
        "• ✨ В веб-версии и Mini App доступны те же чаты, файлы и промпты.\n\n"
        "<i>Веб-версия:</i> <code>" + html.escape(settings.webapp_url or settings.local_url) + "</code>"
    )


def settings_screen(db: Database, user: dict) -> tuple[str, InlineKeyboardMarkup]:
    chats = db.list_chats(user["id"])
    chat = db.get_chat(chats[0]["id"]) if chats else None
    prompt_title = chat.get("prompt_title") if chat else None
    temp = float(user.get("temperature", 0.8))
    memory = int(user.get("history_limit", 20))
    text = (
        "⚙️ <b>Настройки Astra AI</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌡 <b>Креативность:</b> <code>{temp:.1f}</code>\n"
        "<i>Ниже — точнее и стабильнее, выше — творчески и неожиданнее.</i>\n\n"
        f"💾 <b>Память диалога:</b> <code>{memory}</code> сообщений\n"
        "<i>Сколько последних сообщений ИИ учитывает в контексте.</i>\n\n"
        f"✨ <b>Активный промпт:</b> {html.escape(prompt_title) if prompt_title else '<i>нет</i>'}"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🌡 Креативность: {temp:.1f}", callback_data="set:temp"),
                InlineKeyboardButton(text=f"💾 Память: {memory}", callback_data="set:mem"),
            ],
            [
                InlineKeyboardButton(text="🆕 Новый чат", callback_data="menu:new"),
                InlineKeyboardButton(text="📊 Статистика", callback_data="set:stats"),
            ],
            [InlineKeyboardButton(text="✖️ Закрыть", callback_data="set:close")],
        ]
    )
    return text, kb


def stats_screen(db: Database, user: dict, settings: Settings) -> tuple[str, InlineKeyboardMarkup]:
    stats = db.get_user_stats(user["id"])
    chats = db.list_chats(user["id"])
    chat = db.get_chat(chats[0]["id"]) if chats else None
    active_msgs = int(chat.get("message_count") or 0) if chat else 0
    prompt_title = chat.get("prompt_title") if chat else None
    text = (
        "📊 <b>Статистика</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🧠 <b>Модель:</b> <code>{html.escape(settings.ai_model)}</code>\n"
        f"💬 <b>Чатов:</b> {stats['chats']} · <b>сообщений:</b> {stats['messages']}\n"
        f"📝 <b>Твоих промптов:</b> {stats['prompts']}\n"
        f"📎 <b>Загружено файлов:</b> {stats['files']}\n"
        f"🌡 <b>Креативность:</b> {float(user['temperature']):.1f} · <b>память:</b> {int(user['history_limit'])}\n"
        f"✨ <b>Активный промпт:</b> {html.escape(prompt_title) if prompt_title else '<i>нет</i>'}\n"
        f"🗂 <b>Сообщений в текущем чате:</b> {active_msgs}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ К настройкам", callback_data="set:show")]])
    return text, kb


async def cb_edit(cb: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    if not cb.message:
        return
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        with suppress(TelegramAPIError):
            await cb.bot.send_message(cb.from_user.id, text, reply_markup=kb)
    except TelegramAPIError:
        with suppress(TelegramAPIError):
            await cb.bot.send_message(cb.from_user.id, text, reply_markup=kb)


# ───────────────────────────── Промпты ─────────────────────────────

def prompts_screen(db: Database, viewer_id: int, page: int = 0, mine: bool = False, query: str = "") -> tuple[str, InlineKeyboardMarkup]:
    rows = db.list_prompts(viewer_id=viewer_id, query=query, only_mine=viewer_id if mine else None)
    total = len(rows)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    items = rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    title = "👤 <b>Мои промпты</b>" if mine else "📚 <b>Библиотека промптов</b>"
    lines = [title, "━━━━━━━━━━━━━━━━━━━━━━"]
    if query:
        lines.append(f"🔍 Поиск: <b>{html.escape(query)}</b>")
    lines.append(f"<i>Найдено: {total}. Нажми на промпт, чтобы открыть карточку и применить его.</i>")
    if not items:
        lines.append("")
        lines.append("Пока здесь пусто ✨ Добавь первый промпт кнопкой ниже.")
    lines.append("")
    lines.append("🔒 — текст скрыт автором, но промпт можно применить.")

    kb_rows: list[list[InlineKeyboardButton]] = []
    for p in items:
        author = p.get("author_display_name") or p.get("author_username") or ""
        lock = " 🔒" if p.get("is_hidden") else ""
        label = f"📌 {p['title'][:32]}{lock} · {author[:18]}"
        kb_rows.append([InlineKeyboardButton(text=label[:64], callback_data=f"p:view:{p['id']}")])

    nav: list[InlineKeyboardButton] = []
    prefix = "mine" if mine else "list"
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"p:{prefix}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="p:noop"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"p:{prefix}:{page + 1}"))
    kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton(text="➕ Добавить промпт", callback_data="p:add")])
    if mine:
        kb_rows.append([InlineKeyboardButton(text="📚 Все промпты", callback_data="p:list:0")])
    else:
        kb_rows.append([InlineKeyboardButton(text="👤 Мои промпты", callback_data="p:mine:0")])
    kb_rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


def prompt_view_text(p: dict, viewer_id: int) -> str:
    owner = p["user_id"] == viewer_id
    author = p.get("author_display_name") or p.get("author_username") or "—"
    lines = [
        f"📌 <b>{html.escape(p['title'])}</b>",
        f"🏷 <i>{html.escape(p.get('category') or PROMPT_CATEGORY)}</i> · 👤 {html.escape(author)}" + (" · <i>это твой промпт</i>" if owner else ""),
        "",
    ]
    if p.get("description"):
        lines.extend([html.escape(p["description"]), ""])
    if owner or not p.get("is_hidden"):
        content = p["content"]
        note = ""
        if len(content) > 1800:
            content = content[:1800].rstrip() + "…"
            note = "\n<i>…текст обрезан в Telegram — полностью виден в веб-версии и при редактировании.</i>"
        lines.append("<b>Текст промпта:</b>")
        lines.append(f"<blockquote expandable>{html.escape(content)}</blockquote>" + note)
        if p.get("is_hidden"):
            lines.extend(["", "🔒 <i>Содержимое скрыто от других пользователей.</i>"])
    else:
        lines.append("🔒 <b>Содержимое скрыто автором.</b>")
        lines.append("<i>Ты можешь применить этот промпт — ИИ получит его текст, но тебе он не покажется.</i>")
    lines.extend(["", f"📊 Применений: <b>{int(p.get('uses') or 0)}</b>"])
    return "\n".join(lines)


def prompt_view_kb(p: dict, viewer_id: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="✅ Применить к текущему чату", callback_data=f"p:apply:{p['id']}")]]
    if p["user_id"] == viewer_id:
        hide_label = "🌐 Показывать текст всем" if p.get("is_hidden") else "🔒 Скрыть текст от других"
        rows.append(
            [
                InlineKeyboardButton(text="✏️ Изменить", callback_data=f"p:edit:{p['id']}"),
                InlineKeyboardButton(text=hide_label, callback_data=f"p:toggle:{p['id']}"),
            ]
        )
        rows.append([InlineKeyboardButton(text="🗑 Удалить", callback_data=f"p:del:{p['id']}")])
    rows.append(
        [
            InlineKeyboardButton(text="⬅️ К списку", callback_data="p:list:0"),
            InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def prompt_preview_text(title: str, content: str) -> str:
    preview = content if len(content) <= 1200 else content[:1200].rstrip() + "…"
    lines = [
        "👀 <b>Предпросмотр промпта</b>",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "",
        f"📌 <b>{html.escape(title)}</b>",
        "",
        f"<blockquote expandable>{html.escape(preview)}</blockquote>",
        "",
        "<b>Шаг 3 из 3.</b> Кто сможет увидеть текст промпта?",
        "",
        "🌐 <b>Показывать всем</b> — текст увидят все пользователи библиотеки.",
        "🔒 <b>Скрыть текст</b> — другие увидят только название и описание, но смогут применить промпт (ИИ получит его текст).",
    ]
    return "\n".join(lines)


def visibility_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🌐 Показывать всем", callback_data="p:vis:0")],
            [InlineKeyboardButton(text="🔒 Скрыть текст от других", callback_data="p:vis:1")],
            [InlineKeyboardButton(text="✖️ Отмена", callback_data="p:cancel")],
        ]
    )


# ───────────────────────────── Генерация ответа ─────────────────────────────

async def safe_edit(bot: Bot, chat_id: int, message_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> bool:
    try:
        await bot.edit_message_text(
            chat_id=chat_id, message_id=message_id, text=text, reply_markup=reply_markup, parse_mode=ParseMode.HTML
        )
        return True
    except TelegramBadRequest as exc:
        low = str(exc).lower()
        if "message is not modified" in low:
            return True
        if "message to edit not found" in low:
            return False
        if "entit" in low or "parse" in low:
            plain = html.unescape(re.sub(r"<[^>]+>", "", text))
            try:
                await bot.edit_message_text(
                    chat_id=chat_id, message_id=message_id, text=plain, reply_markup=reply_markup, parse_mode=None
                )
                return True
            except TelegramAPIError:
                return False
        logger.debug("edit failed: %s", exc)
        return False
    except TelegramAPIError as exc:
        logger.debug("edit failed: %s", exc)
        return False


async def _typing_loop(bot: Bot, chat_id: int, stop: asyncio.Event) -> None:
    with suppress(Exception):
        await bot.send_chat_action(chat_id, ChatAction.TYPING)
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=4.0)
        except asyncio.TimeoutError:
            with suppress(Exception):
                await bot.send_chat_action(chat_id, ChatAction.TYPING)


def _live_html(text: str) -> str:
    rendered = markdown_to_telegram_html(text)
    if len(rendered) > 3600:
        return html.escape(text[-1200:])
    return rendered


async def send_code_files(bot: Bot, chat_id: int, full_text: str) -> int:
    """Отправляет блоки кода из ответа отдельными файлами."""
    counters: dict[str, int] = {}
    sent = 0
    for block in extract_code_blocks(full_text)[:10]:
        lang = block["lang"]
        first = file_name_for_lang(lang, 1)
        if not first:
            continue
        base = first[0]
        counters[base] = counters.get(base, 0) + 1
        info = file_name_for_lang(lang, counters[base])
        if not info:
            continue
        filename, _ext = info
        data = block["code"].encode("utf-8")
        if len(data) > 1024 * 1024:
            continue
        try:
            await bot.send_document(
                chat_id,
                BufferedInputFile(data, filename=filename),
                caption=f"📄 <b>Файл с кодом:</b> <code>{html.escape(filename)}</code>",
                parse_mode=ParseMode.HTML,
            )
            sent += 1
        except TelegramAPIError as exc:
            logger.warning("send_code_files: %s (%s)", filename, exc)
    return sent


async def generate_and_reply(
    bot: Bot,
    chat_id: int,
    db: Database,
    settings: Settings,
    user: dict,
    chat: dict,
    api_messages: list[dict],
    model: str,
    temperature: float,
) -> None:
    """Стримит ответ в Telegram. Если появляется блок кода — стриминг прекращается,
    а готовый ответ приходит целиком (плюс файлы с кодом)."""
    started = time.monotonic()
    header = f"✨ <b>Astra</b> · <code>{html.escape(model)}</code>\n"
    try:
        placeholder = await bot.send_message(chat_id, "⏳ <i>Думаю над ответом…</i>", parse_mode=ParseMode.HTML)
    except TelegramAPIError as exc:
        logger.warning("cannot send placeholder: %s", exc)
        return
    placeholder_id = placeholder.message_id

    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(_typing_loop(bot, chat_id, stop_typing))
    full = ""
    code_mode = False
    live_enabled = True
    last_edit = time.monotonic()
    try:
        async for delta in ai.stream_completion(settings, api_messages, temperature=temperature, model=model):
            full += delta
            if not code_mode and has_code_fence(full):
                code_mode = True
                live_enabled = False
                await safe_edit(
                    bot,
                    chat_id,
                    placeholder_id,
                    f"{header}🧩 <b>Генерирую ответ с кодом…</b>\n<i>Сообщения с кодом не стримятся — ответ появится целиком.</i>",
                )
                continue
            if code_mode or not live_enabled:
                continue
            now = time.monotonic()
            if now - last_edit >= 1.15:
                last_edit = now
                if len(full) > 2600:
                    live_enabled = False
                    await safe_edit(bot, chat_id, placeholder_id, f"{header}✍️ <i>Пишу длинный ответ…</i>")
                    continue
                await safe_edit(bot, chat_id, placeholder_id, f"{header}\n{_live_html(full)} ▍")

        if not full.strip():
            raise ai.AIError("🫥 Модель вернула пустой ответ. Попробуй переформулировать запрос.")

        duration_ms = int((time.monotonic() - started) * 1000)
        chunks_md = split_markdown_for_telegram(full)
        if not chunks_md:
            chunks_md = [full]
        html_chunks = [markdown_to_telegram_html(chunk) or html.escape(chunk) for chunk in chunks_md]
        total_parts = len(html_chunks)
        footer = f"<i>⏱ {duration_ms / 1000:.1f} с · 🧠 {html.escape(model)}</i>"
        footer_sent = False

        for idx, chunk_html in enumerate(html_chunks):
            if idx == total_parts - 1:
                candidate = chunk_html + "\n\n" + footer
                if len(candidate) <= 4000:
                    chunk_html = candidate
                    footer_sent = True
            if idx == 0:
                ok = await safe_edit(bot, chat_id, placeholder_id, chunk_html)
                if not ok:
                    with suppress(TelegramAPIError):
                        await bot.send_message(chat_id, chunk_html, parse_mode=ParseMode.HTML)
            else:
                with suppress(TelegramAPIError):
                    await bot.send_message(chat_id, chunk_html, parse_mode=ParseMode.HTML)
        if not footer_sent:
            with suppress(TelegramAPIError):
                await bot.send_message(chat_id, footer, parse_mode=ParseMode.HTML)

        db.add_message(chat["id"], "assistant", full, model=model, duration_ms=duration_ms)
        db.touch_chat(chat["id"])

        files_sent = await send_code_files(bot, chat_id, full)
        logger.info(
            "answer: chat=%s chars=%s code_mode=%s files=%s %.1fs",
            chat["id"], len(full), code_mode, files_sent, duration_ms / 1000,
        )
    except ai.AIError as exc:
        err_html = f"⚠️ <b>Не получилось получить ответ</b>\n\n{html.escape(exc.user_message)}"
        if not await safe_edit(bot, chat_id, placeholder_id, err_html):
            with suppress(TelegramAPIError):
                await bot.send_message(chat_id, err_html, parse_mode=ParseMode.HTML)
    except Exception:
        logger.exception("generation failed")
        err_html = "💥 <b>Внутренняя ошибка</b>\nПопробуй ещё раз чуть позже."
        if not await safe_edit(bot, chat_id, placeholder_id, err_html):
            with suppress(TelegramAPIError):
                await bot.send_message(chat_id, err_html, parse_mode=ParseMode.HTML)
    finally:
        stop_typing.set()
        typing_task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await typing_task


# ───────────────────────────── Сборка диспетчера ─────────────────────────────

def create_dispatcher(settings: Settings, db: Database) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    router = Router()
    dp.include_router(router)

    # ===== Команды (работают в любом состоянии) =====

    @router.message(CommandStart(), private)
    async def cmd_start(message: Message, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, message.from_user)
        await message.answer(home_text(settings, user), reply_markup=main_reply_kb(), parse_mode=ParseMode.HTML)
        await message.answer("✨ <i>Быстрые действия:</i>", reply_markup=home_inline_kb(settings), parse_mode=ParseMode.HTML)

    @router.message(Command("help", "menu"), private)
    async def cmd_help(message: Message, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, message.from_user)
        await message.answer(home_text(settings, user), reply_markup=main_reply_kb(), parse_mode=ParseMode.HTML)
        await message.answer(help_text(settings), reply_markup=home_inline_kb(settings), parse_mode=ParseMode.HTML)

    @router.message(Command("cancel"), private)
    async def cmd_cancel(message: Message, state: FSMContext) -> None:
        current = await state.get_state()
        await state.clear()
        if current:
            await message.answer("✖️ Действие отменено. Напиши сообщение, чтобы продолжить диалог.")
        else:
            await message.answer("Нечего отменять 🙂 Напиши сообщение или выбери действие в /start.")

    async def _new_chat(message: Message, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, message.from_user)
        db.create_chat(user["id"], "Новый чат")
        await message.answer(
            "🆕 <b>Новый чат создан!</b>\n\n"
            "История прошлого диалога сохранена — она доступна в веб-версии и Mini App.\n"
            "Напиши сообщение или прикрепи файл 👇",
            reply_markup=main_reply_kb(),
            parse_mode=ParseMode.HTML,
        )

    @router.message(Command("new", "reset"), private)
    async def cmd_new(message: Message, state: FSMContext) -> None:
        await _new_chat(message, state)

    @router.message(Command("prompts"), private)
    async def cmd_prompts(message: Message, command: CommandObject) -> None:
        user = ensure_user(db, message.from_user)
        query = (command.args or "").strip()
        text, kb = prompts_screen(db, user["id"], 0, False, query)
        await message.answer(text, reply_markup=kb, parse_mode=ParseMode.HTML)

    async def _begin_add(target_message: Message, state: FSMContext) -> None:
        await state.clear()
        await state.set_state(PromptForm.title)
        await state.update_data(edit_id=None)
        await target_message.answer(
            "📝 <b>Новый промпт</b>\n\n"
            "<b>Шаг 1 из 3.</b> Отправь <b>название</b> промпта (до 80 символов).\n\n"
            "<i>Например: «Ревью Python-кода» или «Посты для Telegram».</i>\n\n"
            "/cancel — отменить.",
            parse_mode=ParseMode.HTML,
        )

    @router.message(Command("addprompt"), private)
    async def cmd_addprompt(message: Message, state: FSMContext) -> None:
        ensure_user(db, message.from_user)
        await _begin_add(message, state)

    @router.message(Command("settings"), private)
    async def cmd_settings(message: Message, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, message.from_user)
        text, kb = settings_screen(db, user)
        await message.answer(text, reply_markup=kb, parse_mode=ParseMode.HTML)

    @router.message(Command("stats"), private)
    async def cmd_stats(message: Message, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, message.from_user)
        text, kb = stats_screen(db, user, settings)
        await message.answer(text, reply_markup=kb, parse_mode=ParseMode.HTML)

    @router.message(Command("mini"), private)
    async def cmd_mini(message: Message) -> None:
        user = ensure_user(db, message.from_user)
        webapp = (settings.webapp_url or "").strip()
        if webapp.startswith("https://"):
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✨ Открыть Mini App", web_app=WebAppInfo(url=webapp))]])
            await message.answer("✨ <b>Astra AI Mini App</b>\nТот же чат, файлы и библиотека промптов — в красивом интерфейсе.", reply_markup=kb, parse_mode=ParseMode.HTML)
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🌐 Открыть веб-версию", url=webapp or settings.local_url)]])
            await message.answer(
                "🌐 <b>Веб-версия Astra AI</b>\n"
                f"Адрес: <code>{html.escape(webapp or settings.local_url)}</code>\n\n"
                "<i>Чтобы открыть как Telegram Mini App, укажи публичный HTTPS-адрес в переменной WEBAPP_URL файла .env "
                "(например, через ngrok или cloudflared) и перезапусти сервер.</i>",
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )

    # ===== Меню / навигация =====

    @router.callback_query(F.data == "menu:home")
    async def cb_menu_home(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, cb.from_user)
        await cb_edit(cb, home_text(settings, user), home_inline_kb(settings))
        await cb.answer()

    @router.callback_query(F.data == "menu:new")
    async def cb_menu_new(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        user = ensure_user(db, cb.from_user)
        chat = db.create_chat(user["id"], "Новый чат")
        await cb_edit(
            cb,
            "🆕 <b>Новый чат создан!</b>\n\n"
            f"💬 Чат <code>#{chat['id']}</code> готов. Напиши сообщение или прикрепи файл 👇",
        )
        await cb.answer("Новый чат готов ✨")

    @router.callback_query(F.data == "menu:files")
    async def cb_menu_files(cb: CallbackQuery) -> None:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home")]])
        await cb_edit(cb, files_help_text(), kb)
        await cb.answer()

    # ===== Настройки =====

    @router.callback_query(F.data == "set:show")
    async def cb_set_show(cb: CallbackQuery) -> None:
        user = ensure_user(db, cb.from_user)
        text, kb = settings_screen(db, user)
        await cb_edit(cb, text, kb)
        await cb.answer()

    @router.callback_query(F.data == "set:temp")
    async def cb_set_temp(cb: CallbackQuery) -> None:
        user = ensure_user(db, cb.from_user)
        temps = [round(i * 0.2, 1) for i in range(11)]
        cur = float(user.get("temperature", 0.8))
        idx = min(range(len(temps)), key=lambda i: abs(temps[i] - cur))
        nxt = temps[(idx + 1) % len(temps)]
        user = db.update_user(user["id"], temperature=nxt) or user
        await cb.answer(f"🌡 Креативность: {nxt:.1f}")
        text, kb = settings_screen(db, user)
        await cb_edit(cb, text, kb)

    @router.callback_query(F.data == "set:mem")
    async def cb_set_mem(cb: CallbackQuery) -> None:
        user = ensure_user(db, cb.from_user)
        opts = [10, 20, 40, 60]
        cur = int(user.get("history_limit", 20))
        nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else 20
        user = db.update_user(user["id"], history_limit=nxt) or user
        await cb.answer(f"💾 Память: {nxt} сообщений")
        text, kb = settings_screen(db, user)
        await cb_edit(cb, text, kb)

    @router.callback_query(F.data == "set:stats")
    async def cb_set_stats(cb: CallbackQuery) -> None:
        user = ensure_user(db, cb.from_user)
        text, kb = stats_screen(db, user, settings)
        await cb_edit(cb, text, kb)
        await cb.answer()

    @router.callback_query(F.data == "set:close")
    async def cb_set_close(cb: CallbackQuery) -> None:
        await cb.answer()
        if cb.message:
            with suppress(TelegramAPIError):
                await cb.message.delete()

    # ===== Библиотека промптов =====

    @router.callback_query(F.data == "p:noop")
    async def cb_p_noop(cb: CallbackQuery) -> None:
        await cb.answer()

    async def _show_list(cb: CallbackQuery, page: int, mine: bool) -> None:
        user = ensure_user(db, cb.from_user)
        text, kb = prompts_screen(db, user["id"], page, mine)
        await cb_edit(cb, text, kb)

    @router.callback_query(F.data.startswith("p:list:"))
    async def cb_p_list(cb: CallbackQuery) -> None:
        page = _parse_int(cb.data.split(":")[-1], 0)
        await _show_list(cb, page, False)
        await cb.answer()

    @router.callback_query(F.data.startswith("p:mine:"))
    async def cb_p_mine(cb: CallbackQuery) -> None:
        page = _parse_int(cb.data.split(":")[-1], 0)
        await _show_list(cb, page, True)
        await cb.answer()

    @router.callback_query(F.data.startswith("p:view:"))
    async def cb_p_view(cb: CallbackQuery) -> None:
        prompt = db.get_prompt(_parse_int(cb.data.split(":")[-1], 0))
        if not prompt:
            await cb.answer("Промпт не найден — возможно, он удалён", show_alert=True)
            return
        user = ensure_user(db, cb.from_user)
        await cb_edit(cb, prompt_view_text(prompt, user["id"]), prompt_view_kb(prompt, user["id"]))
        await cb.answer()

    @router.callback_query(F.data == "p:add")
    async def cb_p_add(cb: CallbackQuery, state: FSMContext) -> None:
        ensure_user(db, cb.from_user)
        await state.clear()
        await state.set_state(PromptForm.title)
        await state.update_data(edit_id=None)
        await cb_edit(
            cb,
            "📝 <b>Новый промпт</b>\n\n"
            "<b>Шаг 1 из 3.</b> Отправь <b>название</b> промпта (до 80 символов).\n\n"
            "<i>Например: «Ревью Python-кода» или «Посты для Telegram».</i>\n\n"
            "/cancel — отменить.",
        )
        await cb.answer()

    @router.callback_query(F.data.startswith("p:edit:"))
    async def cb_p_edit(cb: CallbackQuery, state: FSMContext) -> None:
        prompt = db.get_prompt(_parse_int(cb.data.split(":")[-1], 0))
        user = ensure_user(db, cb.from_user)
        if not prompt or prompt["user_id"] != user["id"]:
            await cb.answer("Редактировать можно только свои промпты", show_alert=True)
            return
        await state.clear()
        await state.set_state(PromptForm.title)
        await state.update_data(edit_id=prompt["id"], old_title=prompt["title"])
        await cb_edit(
            cb,
            f"✏️ <b>Редактирование промпта</b>\n\n"
            f"<b>Шаг 1 из 3.</b> Отправь новое <b>название</b> (сейчас: «{html.escape(prompt['title'])}»).\n\n"
            "/cancel — отменить.",
        )
        await cb.answer()

    @router.callback_query(F.data.startswith("p:toggle:"))
    async def cb_p_toggle(cb: CallbackQuery) -> None:
        prompt = db.get_prompt(_parse_int(cb.data.split(":")[-1], 0))
        user = ensure_user(db, cb.from_user)
        if not prompt or prompt["user_id"] != user["id"]:
            await cb.answer("Это может сделать только автор промпта", show_alert=True)
            return
        updated = db.update_prompt(prompt["id"], is_hidden=not bool(prompt["is_hidden"]))
        await cb.answer("🔒 Текст скрыт от других" if updated and updated["is_hidden"] else "🌐 Текст видят все")
        if updated:
            await cb_edit(cb, prompt_view_text(updated, user["id"]), prompt_view_kb(updated, user["id"]))

    @router.callback_query(F.data.startswith("p:del:"))
    async def cb_p_del(cb: CallbackQuery) -> None:
        prompt = db.get_prompt(_parse_int(cb.data.split(":")[-1], 0))
        user = ensure_user(db, cb.from_user)
        if not prompt or prompt["user_id"] != user["id"]:
            await cb.answer("Удалить можно только свой промпт", show_alert=True)
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"p:delok:{prompt['id']}")],
                [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"p:view:{prompt['id']}")],
            ]
        )
        await cb_edit(cb, f"🗑 <b>Удалить промпт «{html.escape(prompt['title'])}»?</b>\n\nЭто действие нельзя отменить.", kb)
        await cb.answer()

    @router.callback_query(F.data.startswith("p:delok:"))
    async def cb_p_delok(cb: CallbackQuery) -> None:
        prompt = db.get_prompt(_parse_int(cb.data.split(":")[-1], 0))
        user = ensure_user(db, cb.from_user)
        if not prompt or prompt["user_id"] != user["id"]:
            await cb.answer("Удалить можно только свой промпт", show_alert=True)
            return
        title = prompt["title"]
        db.delete_prompt(prompt["id"])
        text, kb = prompts_screen(db, user["id"], 0, True)
        await cb_edit(cb, f"🗑 Промпт «{html.escape(title)}» удалён.\n\n" + text, kb)
        await cb.answer("Удалено")

    @router.callback_query(F.data.startswith("p:apply:"))
    async def cb_p_apply(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        prompt = db.get_prompt(_parse_int(cb.data.split(":")[-1], 0))
        if not prompt:
            await cb.answer("Промпт не найден — возможно, он удалён", show_alert=True)
            return
        user = ensure_user(db, cb.from_user)
        chat = get_current_chat(db, user)
        db.set_chat_prompt(chat["id"], prompt["id"])
        db.increment_prompt_uses(prompt["id"])
        db.touch_chat(chat["id"])
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Отменить промпт", callback_data="p:unapply")]])
        owner_note = "" if prompt["user_id"] == user["id"] or not prompt["is_hidden"] else "\n<i>Текст промпта скрыт автором — ИИ получит его, но тебе он не показывается.</i>"
        await cb.bot.send_message(
            cb.from_user.id,
            f"✅ Промпт <b>«{html.escape(prompt['title'])}»</b> применён к текущему чату.{owner_note}\n"
            "<i>Он будет действовать во всех следующих сообщениях.</i>",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        await cb.answer("Промпт применён ✨")

    @router.callback_query(F.data == "p:unapply")
    async def cb_p_unapply(cb: CallbackQuery) -> None:
        user = ensure_user(db, cb.from_user)
        chat = get_current_chat(db, user)
        db.set_chat_prompt(chat["id"], None)
        await cb_edit(cb, "✖️ Промпт отменён — общаемся как обычно ✨")
        await cb.answer("Промпт отменён")

    @router.callback_query(F.data == "p:cancel")
    async def cb_p_cancel(cb: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await cb_edit(cb, "✖️ Создание промпта отменено.")
        await cb.answer()

    @router.callback_query(F.data.startswith("p:vis:"))
    async def cb_p_vis(cb: CallbackQuery, state: FSMContext) -> None:
        data = await state.get_data()
        title = data.get("title")
        content = data.get("content")
        if not title or not content:
            await cb.answer("Сессия устарела — начни заново: /addprompt", show_alert=True)
            await state.clear()
            return
        is_hidden = cb.data.endswith(":1")
        user = ensure_user(db, cb.from_user)
        edit_id = data.get("edit_id")
        try:
            if edit_id:
                existing = db.get_prompt(int(edit_id))
                if not existing or existing["user_id"] != user["id"]:
                    await cb.answer("Промпт не найден", show_alert=True)
                    await state.clear()
                    return
                prompt = db.update_prompt(int(edit_id), title=title, content=content, is_hidden=is_hidden)
                action = "обновлён"
            else:
                prompt = db.create_prompt(
                    user_id=user["id"], title=title, content=content, description="", category=PROMPT_CATEGORY, is_hidden=is_hidden
                )
                action = "создан"
        except Exception:
            logger.exception("failed to save prompt")
            await cb.answer("Не удалось сохранить промпт", show_alert=True)
            return
        await state.clear()
        if not prompt:
            await cb.answer("Не удалось сохранить промпт", show_alert=True)
            return
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="👁 Открыть промпт", callback_data=f"p:view:{prompt['id']}")],
                [InlineKeyboardButton(text="➕ Ещё промпт", callback_data="p:add"), InlineKeyboardButton(text="📚 К списку", callback_data="p:list:0")],
            ]
        )
        visibility = "🔒 текст скрыт от других" if is_hidden else "🌐 текст видят все"
        await cb_edit(
            cb,
            f"✅ <b>Промпт {action}!</b>\n\n📌 <b>{html.escape(prompt['title'])}</b>\nРежим: {visibility}\n\n"
            "<i>Промпт уже доступен в библиотеке — его можно применить к чату.</i>",
            kb,
        )
        await cb.answer("Готово ✨")

    # ===== FSM: добавление / редактирование промпта =====

    @router.message(PromptForm.title, F.text, private)
    async def pf_title(message: Message, state: FSMContext) -> None:
        raw = (message.text or "").strip()
        if raw in (BTN_NEW, BTN_PROMPTS, BTN_SETTINGS, BTN_HELP):
            await message.answer("Сейчас мы создаём промпт 🌱 Отправь название текстом или /cancel — отменить.")
            return
        if raw.startswith("/"):
            await message.answer("Это похоже на команду. Отправь название промпта текстом или /cancel — отменить.")
            return
        title = " ".join(raw.split())
        if len(title) < 2:
            await message.answer("Слишком короткое название — нужно минимум 2 символа. Попробуй ещё раз:")
            return
        if len(title) > 80:
            await message.answer("Слишком длинное название — максимум 80 символов. Сократи:")
            return
        data = await state.get_data()
        await state.update_data(title=title)
        await state.set_state(PromptForm.content)
        if data.get("edit_id"):
            await message.answer(
                f"📝 <b>Шаг 2 из 3.</b> Отправь новый <b>текст промпта</b> — инструкцию для ИИ (до 6000 символов).\n\n"
                "<i>/cancel — отменить.</i>",
                parse_mode=ParseMode.HTML,
            )
        else:
            await message.answer(
                "📝 <b>Шаг 2 из 3.</b> Отправь <b>текст промпта</b> — инструкцию для ИИ (до 6000 символов).\n\n"
                "<i>Можно с переносами строк. /cancel — отменить.</i>",
                parse_mode=ParseMode.HTML,
            )

    @router.message(PromptForm.content, F.text, private)
    async def pf_content(message: Message, state: FSMContext) -> None:
        raw = (message.text or "").strip()
        if raw in (BTN_NEW, BTN_PROMPTS, BTN_SETTINGS, BTN_HELP):
            await message.answer("Сейчас мы создаём промпт 🌱 Отправь текст промпта или /cancel — отменить.")
            return
        if raw.startswith("/") and raw.split()[0].lstrip("/").split("@")[0].lower() in KNOWN_COMMANDS:
            return
        if len(raw) < 5:
            await message.answer("Текст промпта слишком короткий — нужно хотя бы 5 символов. Попробуй ещё раз:")
            return
        if len(raw) > 6000:
            await message.answer("Слишком длинный текст — максимум 6000 символов. Сократи:")
            return
        data = await state.get_data()
        title = data.get("title") or "Промпт"
        await state.update_data(content=raw)
        await state.set_state(PromptForm.visibility)
        await message.answer(prompt_preview_text(title, raw), reply_markup=visibility_kb(), parse_mode=ParseMode.HTML)

    @router.message(StateFilter(PromptForm.title, PromptForm.content), private)
    async def pf_non_text(message: Message) -> None:
        await message.answer("Отправь текстовое сообщение или /cancel — отменить.")

    @router.message(PromptForm.visibility, private)
    async def pf_wait_buttons(message: Message) -> None:
        await message.answer("Выбери вариант кнопками под предпросмотром или отправь /cancel — отменить.")

    # ===== Кнопки нижней клавиатуры =====

    @router.message(StateFilter(None), F.text == BTN_NEW, private)
    async def btn_new(message: Message, state: FSMContext) -> None:
        await _new_chat(message, state)

    @router.message(StateFilter(None), F.text == BTN_PROMPTS, private)
    async def btn_prompts(message: Message) -> None:
        user = ensure_user(db, message.from_user)
        text, kb = prompts_screen(db, user["id"], 0, False)
        await message.answer(text, reply_markup=kb, parse_mode=ParseMode.HTML)

    @router.message(StateFilter(None), F.text == BTN_SETTINGS, private)
    async def btn_settings(message: Message) -> None:
        user = ensure_user(db, message.from_user)
        text, kb = settings_screen(db, user)
        await message.answer(text, reply_markup=kb, parse_mode=ParseMode.HTML)

    @router.message(StateFilter(None), F.text == BTN_HELP, private)
    async def btn_help(message: Message) -> None:
        ensure_user(db, message.from_user)
        await message.answer(help_text(settings), reply_markup=home_inline_kb(settings), parse_mode=ParseMode.HTML)

    # ===== Файлы =====

    @router.callback_query(F.data == "files:clear")
    async def cb_files_clear(cb: CallbackQuery) -> None:
        user = ensure_user(db, cb.from_user)
        db.clear_pending(user["id"])
        await cb_edit(cb, "📎 Прикреплённые файлы убраны. Пришли новые файлы или просто напиши сообщение.")
        await cb.answer("Файлы убраны")

    async def _attach_file(message: Message, bot: Bot, name: str, data: bytes) -> None:
        user = ensure_user(db, message.from_user)
        pending = db.get_pending_files(user["id"])
        if len(pending) >= MAX_FILES_PER_MESSAGE:
            await message.answer(f"📎 Уже прикреплено {MAX_FILES_PER_MESSAGE} файлов — напиши задание к ним, и я отправлю их ИИ.")
            return
        try:
            rec = save_upload(db, settings, user["id"], name, data)
        except UploadError as exc:
            await message.answer("⚠️ " + html.escape(exc.message), parse_mode=ParseMode.HTML)
            return
        db.add_pending(user["id"], rec["id"])
        pending = db.get_pending_files(user["id"])
        lines = ["📎 <b>Файлы прикреплены к следующему сообщению:</b>", ""]
        for item in pending:
            icon = "🖼" if item["kind"] == "image" else "📄"
            lines.append(f"{icon} <code>{html.escape(item['name'])}</code> — {human_size(int(item['size']))}")
        lines.extend(
            [
                "",
                "<i>Теперь напиши, что сделать с файлом(ами). Например: «найди ошибки», «улучши дизайн», «объясни код».</i>",
            ]
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Убрать файлы", callback_data="files:clear")]])
        await message.answer("\n".join(lines), reply_markup=kb, parse_mode=ParseMode.HTML)

    @router.message(StateFilter(None), F.document, private)
    async def on_document(message: Message, bot: Bot) -> None:
        doc = message.document
        if not doc:
            return
        name = doc.file_name or f"file_{doc.file_unique_id}"
        ext = file_ext(name)
        if ext not in ALLOWED_EXTS:
            shown = f".{ext}" if ext else "без расширения"
            await message.answer(
                f"🤷 Файлы типа <code>{html.escape(shown)}</code> пока не поддерживаются.\n"
                "Можно отправлять код, тексты, конфиги и изображения — например: "
                "<code>.py .txt .html .css .js .json .md .png .jpg</code>.",
                parse_mode=ParseMode.HTML,
            )
            return
        if doc.file_size and doc.file_size > MAX_FILE_SIZE:
            await message.answer(f"⚠️ Файл слишком большой ({human_size(doc.file_size)}). Максимум — {human_size(MAX_FILE_SIZE)}.")
            return
        buffer = io.BytesIO()
        try:
            await bot.download(doc, destination=buffer)
        except Exception as exc:
            logger.warning("download failed: %s", exc)
            await message.answer("😔 Не удалось скачать файл из Telegram. Попробуй отправить его ещё раз.")
            return
        await _attach_file(message, bot, name, buffer.getvalue())

    @router.message(StateFilter(None), F.photo, private)
    async def on_photo(message: Message, bot: Bot) -> None:
        photo = message.photo[-1] if message.photo else None
        if not photo:
            return
        if photo.file_size and photo.file_size > MAX_FILE_SIZE:
            await message.answer(f"⚠️ Фото слишком большое ({human_size(photo.file_size)}). Максимум — {human_size(MAX_FILE_SIZE)}.")
            return
        buffer = io.BytesIO()
        try:
            await bot.download(photo, destination=buffer)
        except Exception as exc:
            logger.warning("photo download failed: %s", exc)
            await message.answer("😔 Не удалось скачать фото из Telegram. Попробуй ещё раз.")
            return
        await _attach_file(message, bot, f"photo_{photo.file_unique_id}.jpg", buffer.getvalue())

    # ===== Главный обработчик текста → ИИ =====

    @router.message(StateFilter(None), F.text, private)
    async def on_text(message: Message, bot: Bot) -> None:
        user = ensure_user(db, message.from_user)
        text = (message.text or "").strip()
        if not text:
            return
        if text.startswith("/"):
            cmd = text.split()[0].lstrip("/").split("@")[0].lower()
            if cmd in KNOWN_COMMANDS:
                return
            await message.answer("🤔 Неизвестная команда. Открой /help — там всё, что я умею.")
            return

        pending = db.get_pending_files(user["id"])
        db.clear_pending(user["id"])
        chat = get_current_chat(db, user)

        first_message = db.count_messages(chat["id"]) == 0
        if first_message or chat["title"] in ("Новый чат", "") or chat["title"].startswith("Файл:"):
            db.rename_chat(chat["id"], ai.make_chat_title(text, pending))

        att_meta = [
            {"id": a["id"], "name": a["name"], "ext": a["ext"], "size": a["size"], "kind": a["kind"]}
            for a in pending
        ]
        user_msg = db.add_message(chat["id"], "user", text, attachments=att_meta)
        db.touch_chat(chat["id"])
        chat = db.get_chat(chat["id"]) or chat

        history = db.get_recent_messages(chat["id"], int(user.get("history_limit") or 20))
        api_messages = ai.build_api_messages(db, user, chat, history, user_msg["id"], pending, settings, prompt_override=None)
        await generate_and_reply(
            bot,
            message.chat.id,
            db,
            settings,
            user,
            chat,
            api_messages,
            model=settings.ai_model,
            temperature=float(user.get("temperature") if user.get("temperature") is not None else 0.8),
        )

    # ===== Прочие сообщения =====

    @router.message(StateFilter(None), private)
    async def on_other(message: Message) -> None:
        await message.answer(
            "🤔 Я понимаю текст, документы и фото. Напиши сообщение или прикрепи файл — например, "
            "<code>.py</code>, <code>.txt</code>, <code>.html</code> или <code>.css</code>.",
            parse_mode=ParseMode.HTML,
        )

    return dp


def _parse_int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


async def run_bot(settings: Settings, db: Database) -> None:
    """Запускает Telegram-бота. При ошибке веб-сервер продолжает работать."""
    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = create_dispatcher(settings, db)
    try:
        with suppress(Exception):
            await bot.set_my_commands(
                [
                    BotCommand(command="start", description="✨ Главное меню"),
                    BotCommand(command="new", description="🆕 Новый чат"),
                    BotCommand(command="prompts", description="📚 Библиотека промптов"),
                    BotCommand(command="addprompt", description="➕ Добавить промпт"),
                    BotCommand(command="settings", description="⚙️ Настройки"),
                    BotCommand(command="stats", description="📊 Статистика"),
                    BotCommand(command="help", description="❓ Помощь"),
                ]
            )
        if settings.webapp_url.startswith("https://"):
            with suppress(Exception):
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(text="✨ Mini App", web_app=WebAppInfo(url=settings.webapp_url))
                )
        me = await bot.get_me()
        logger.info("Telegram-бот @%s запущен", me.username)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types(), handle_signals=False)
    except asyncio.CancelledError:
        logger.info("Telegram-бот останавливается…")
        raise
    except Exception as exc:
        logger.error("Не удалось запустить Telegram-бота: %s. Веб-версия продолжает работать.", exc)
    finally:
        with suppress(Exception):
            await bot.session.close()
