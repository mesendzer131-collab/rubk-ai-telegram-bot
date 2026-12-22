"""Типы файлов, расширения и имена файлов для блоков кода."""
from __future__ import annotations

import re
from pathlib import PurePosixPath

MAX_FILE_SIZE = 5 * 1024 * 1024          # 5 МБ на файл
MAX_FILES_PER_MESSAGE = 10
MAX_TEXT_FILE_CHARS = 40_000             # сколько символов одного файла отдаём ИИ
TOTAL_TEXT_CHARS = 120_000               # общий бюджет текста файлов в одном сообщении

# Расширения, которые читаем как текст/код
TEXT_EXTS: set[str] = {
    "py", "pyw", "pyi", "txt", "text", "md", "markdown", "rst",
    "html", "htm", "xhtml", "css", "scss", "sass", "less",
    "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte",
    "json", "jsonc", "json5", "xml", "svg", "yaml", "yml", "toml",
    "ini", "cfg", "conf", "env", "properties", "csv", "tsv",
    "sql", "graphql", "gql", "proto",
    "sh", "bash", "zsh", "fish", "bat", "cmd", "ps1", "psm1",
    "c", "h", "cpp", "cc", "cxx", "hpp", "hh", "cs",
    "java", "kt", "kts", "scala", "go", "rs", "swift", "dart",
    "php", "rb", "lua", "pl", "r", "m", "mm", "ex", "exs", "erl",
    "dockerfile", "makefile", "cmake", "gitignore", "editorconfig",
    "log", "tex", "srt", "vtt", "asm", "s", "groovy", "gradle",
}

IMAGE_EXTS: set[str] = {"png", "jpg", "jpeg", "webp", "gif", "bmp"}

ALLOWED_EXTS: list[str] = sorted(TEXT_EXTS | IMAGE_EXTS)

# Язык подсветки/фенса по расширению файла
LANG_BY_EXT: dict[str, str] = {
    "py": "python", "pyw": "python", "pyi": "python",
    "js": "javascript", "mjs": "javascript", "cjs": "javascript",
    "jsx": "jsx", "ts": "typescript", "tsx": "tsx",
    "html": "html", "htm": "html", "xhtml": "html", "vue": "vue", "svelte": "svelte",
    "css": "css", "scss": "scss", "sass": "scss", "less": "less",
    "json": "json", "jsonc": "json", "json5": "json",
    "xml": "xml", "svg": "xml", "yaml": "yaml", "yml": "yaml", "toml": "toml",
    "md": "markdown", "markdown": "markdown", "rst": "text", "txt": "text", "text": "text",
    "sql": "sql", "sh": "bash", "bash": "bash", "zsh": "bash", "fish": "bash",
    "bat": "bat", "cmd": "bat", "ps1": "powershell", "psm1": "powershell",
    "c": "c", "h": "c", "cpp": "cpp", "cc": "cpp", "cxx": "cpp", "hpp": "cpp", "hh": "cpp",
    "cs": "csharp", "java": "java", "kt": "kotlin", "kts": "kotlin", "scala": "scala",
    "go": "go", "rs": "rust", "swift": "swift", "dart": "dart", "php": "php",
    "rb": "ruby", "lua": "lua", "r": "r", "pl": "perl",
    "ini": "ini", "cfg": "ini", "conf": "ini", "env": "bash", "properties": "ini",
    "csv": "csv", "tsv": "csv", "dockerfile": "dockerfile", "makefile": "makefile",
    "graphql": "graphql", "gql": "graphql",
}

# Язык из ```блока``` -> (имя файла по умолчанию, расширение)
LANG_FILES: dict[str, tuple[str, str]] = {
    "python": ("main.py", "py"), "py": ("main.py", "py"), "python3": ("main.py", "py"),
    "html": ("index.html", "html"), "htm": ("index.html", "html"), "xhtml": ("index.html", "html"),
    "css": ("style.css", "css"), "scss": ("style.scss", "scss"), "sass": ("style.scss", "scss"), "less": ("style.less", "less"),
    "javascript": ("script.js", "js"), "js": ("script.js", "js"), "mjs": ("script.mjs", "mjs"), "cjs": ("script.cjs", "cjs"),
    "jsx": ("App.jsx", "jsx"), "react": ("App.jsx", "jsx"),
    "typescript": ("main.ts", "ts"), "ts": ("main.ts", "ts"), "tsx": ("App.tsx", "tsx"),
    "json": ("data.json", "json"), "jsonc": ("data.jsonc", "jsonc"),
    "xml": ("file.xml", "xml"), "svg": ("image.svg", "svg"),
    "yaml": ("config.yaml", "yaml"), "yml": ("config.yaml", "yaml"),
    "toml": ("config.toml", "toml"), "ini": ("config.ini", "ini"), "cfg": ("config.cfg", "cfg"),
    "markdown": ("README.md", "md"), "md": ("README.md", "md"),
    "text": ("file.txt", "txt"), "txt": ("file.txt", "txt"), "plaintext": ("file.txt", "txt"),
    "csv": ("data.csv", "csv"),
    "bash": ("script.sh", "sh"), "sh": ("script.sh", "sh"), "shell": ("script.sh", "sh"), "zsh": ("script.sh", "sh"),
    "powershell": ("script.ps1", "ps1"), "ps1": ("script.ps1", "ps1"),
    "bat": ("script.bat", "bat"), "batch": ("script.bat", "bat"), "cmd": ("script.bat", "bat"),
    "c": ("main.c", "c"), "h": ("main.h", "h"),
    "cpp": ("main.cpp", "cpp"), "c++": ("main.cpp", "cpp"), "cplusplus": ("main.cpp", "cpp"), "hpp": ("main.hpp", "hpp"),
    "csharp": ("Program.cs", "cs"), "cs": ("Program.cs", "cs"), "c#": ("Program.cs", "cs"),
    "java": ("Main.java", "java"), "kotlin": ("Main.kt", "kt"), "kt": ("Main.kt", "kt"),
    "go": ("main.go", "go"), "golang": ("main.go", "go"), "rust": ("main.rs", "rs"), "rs": ("main.rs", "rs"),
    "php": ("index.php", "php"), "ruby": ("main.rb", "rb"), "rb": ("main.rb", "rb"),
    "swift": ("main.swift", "swift"), "dart": ("main.dart", "dart"), "lua": ("main.lua", "lua"),
    "r": ("main.r", "r"), "sql": ("query.sql", "sql"), "graphql": ("schema.graphql", "graphql"),
    "vue": ("App.vue", "vue"), "svelte": ("App.svelte", "svelte"),
    "dockerfile": ("Dockerfile", "dockerfile"), "docker": ("Dockerfile", "dockerfile"),
    "makefile": ("Makefile", "makefile"), "scala": ("Main.scala", "scala"),
}

FENCE_RE = re.compile(r"```([A-Za-z0-9_+#.\-]*)[ \t]*\r?\n?([\s\S]*?)(?:```|$)")


def file_ext(name: str) -> str:
    """Расширение файла в нижнем регистре. Dockerfile/Makefile обрабатываются отдельно."""
    base = PurePosixPath((name or "").replace("\\", "/")).name
    lower = base.lower()
    if lower in ("dockerfile", "makefile", "cmakelists.txt", ".gitignore", ".env", ".editorconfig"):
        if lower == "cmakelists.txt":
            return "cmake"
        return lower.lstrip(".")
    if "." in base and not base.startswith("."):
        return base.rsplit(".", 1)[1].lower()
    if "." in base and base.startswith(".") and base.count(".") >= 2:
        return base.rsplit(".", 1)[1].lower()
    return ""


def file_kind(ext: str) -> str | None:
    ext = (ext or "").lower()
    if ext in TEXT_EXTS:
        return "text"
    if ext in IMAGE_EXTS:
        return "image"
    return None


def lang_for_ext(ext: str) -> str:
    ext = (ext or "").lower()
    return LANG_BY_EXT.get(ext, ext if re.fullmatch(r"[a-z0-9+#.\-]{1,20}", ext) else "text")


def safe_filename(name: str) -> str:
    name = PurePosixPath((name or "file").replace("\\", "/")).name.strip() or "file"
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
    if len(name) > 120:
        root, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 12:
            name = root[: 120 - len(ext) - 1] + "." + ext
        else:
            name = name[:120]
    return name


def file_name_for_lang(lang: str, index: int = 1) -> tuple[str, str] | None:
    """Возвращает (имя_файла, расширение) для блока кода или None, если язык неизвестен."""
    mapped = LANG_FILES.get((lang or "").strip().lower())
    if not mapped:
        return None
    base, ext = mapped
    if index <= 1:
        return base, ext
    if "." in base:
        stem, e = base.rsplit(".", 1)
        return f"{stem}_{index}.{e}", ext
    return f"{base}_{index}", ext


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} Б"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} КБ"
    return f"{size / (1024 * 1024):.2f} МБ"
