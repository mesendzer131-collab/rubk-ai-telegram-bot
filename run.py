"""Запуск Astra AI: `python run.py` (или `python -m app.main`)."""
import asyncio
import sys

from app.main import main

if __name__ == "__main__":
    if sys.platform == "win32":
        with __import__("contextlib").suppress(Exception):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
