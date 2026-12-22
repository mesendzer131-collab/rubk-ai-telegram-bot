"""Точка входа Astra AI: веб-сервер (порт 8080) + Telegram-бот (aiogram 3)."""
from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import suppress

import uvicorn

from .bot import run_bot
from .config import load_settings
from .db import Database
from .web import create_app


def _configure_logging() -> None:
    for stream in (sys.stdout, sys.stderr):
        with suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)


def _print_banner(settings, bot_enabled: bool) -> None:
    bot_line = "включён (aiogram 3, polling)" if bot_enabled else "выключен (нет BOT_TOKEN)"
    webapp = settings.webapp_url or "не задан (Mini App откроется после указания HTTPS-адреса в WEBAPP_URL)"
    print()
    print("╔══════════════════════════════════════════════════════════════╗")
    print("║                  ✨  A S T R A   A I  ✨                      ║")
    print("╚══════════════════════════════════════════════════════════════╝")
    print(f"  🌐 Сайт / Mini App :  {settings.local_url}")
    print(f"  🤖 Telegram-бот    :  {bot_line}")
    print(f"  🧠 Модель ИИ       :  {settings.ai_model}  ({settings.ai_base_url})")
    print(f"  🔗 Публичный URL   :  {webapp}")
    print(f"  💾 База данных     :  {settings.db_path}")
    print("──────────────────────────────────────────────────────────────")
    print("  Остановка: Ctrl+C")
    print()


async def main() -> None:
    _configure_logging()
    log = logging.getLogger("astra")
    settings = load_settings()
    db = Database(settings.db_path)
    app = create_app(settings, db)
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        log_level="warning",
        access_log=False,
        log_config=None,
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)

    _print_banner(settings, settings.bot_enabled)
    bot_task: asyncio.Task | None = None
    if settings.bot_enabled:
        bot_task = asyncio.create_task(run_bot(settings, db), name="astra-bot")
    else:
        log.warning("BOT_TOKEN не задан — Telegram-бот отключён, работает только веб-версия")

    try:
        await server.serve()
    finally:
        if bot_task:
            bot_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await bot_task
        db.close()
        log.info("Astra AI остановлен")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
