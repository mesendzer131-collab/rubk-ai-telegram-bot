"""Markdown → Telegram HTML, извлечение блоков кода и разбиение длинных ответов."""
from __future__ import annotations

import html
import re

CODE_FENCE_RE = re.compile(r"```([A-Za-z0-9_+#.\-]*)[ \t]*\r?\n?([\s\S]*?)(?:```|$)")
SAFE_LANG_RE = re.compile(r"[^a-z0-9+#.\-]")


def has_code_fence(text: str) -> bool:
    """Есть ли в тексте блок кода (```)."""
    return "```" in (text or "")


def extract_code_blocks(text: str) -> list[dict[str, str]]:
    """Возвращает список блоков кода: [{'lang': 'python', 'code': '...'}]."""
    blocks: list[dict[str, str]] = []
    for match in CODE_FENCE_RE.finditer(text or ""):
        code = match.group(2)
        if not code or not code.strip():
            continue
        blocks.append({"lang": (match.group(1) or "").strip().lower(), "code": code.rstrip("\n") + "\n"})
    return blocks


def _safe_lang(lang: str) -> str:
    return SAFE_LANG_RE.sub("", (lang or "").lower())[:20]


def _render_inline(raw: str) -> str:
    """Инлайн-разметка одной строки (вход — сырой текст, выход — безопасный Telegram HTML)."""
    escaped = html.escape(raw, quote=False)
    stash: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        stash.append("<code>" + m.group(1) + "</code>")
        return f"\ue000{len(stash) - 1}\ue001"

    escaped = re.sub(r"`([^`\n]+)`", _stash_code, escaped)
    escaped = re.sub(
        r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)",
        r'<a href="\2">\1</a>',
        escaped,
    )
    escaped = re.sub(r"\*\*([^*\n]+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"__([^_\n]+?)__", r"<b>\1</b>", escaped)
    escaped = re.sub(r"~~([^~\n]+?)~~", r"<s>\1</s>", escaped)
    escaped = re.sub(r"\|\|([^|\n]+?)\|\|", r"<tg-spoiler>\1</tg-spoiler>", escaped)
    escaped = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", escaped)
    escaped = re.sub(r"\ue000(\d+)\ue001", lambda m: stash[int(m.group(1))], escaped)
    return escaped


def _render_text_segment(segment: str) -> str:
    if not segment or not segment.strip():
        return ""
    lines = segment.strip("\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            out.append("")
            i += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if heading:
            out.append(f"<b>{_render_inline(heading.group(2).strip())}</b>")
            i += 1
            continue

        if re.fullmatch(r"\s*([-*_])(?:\s*\1){2,}\s*", line):
            out.append("──────────")
            i += 1
            continue

        if re.match(r"^\s*>\s?", line):
            quote_lines: list[str] = []
            while i < len(lines) and re.match(r"^\s*>\s?", lines[i]):
                quote_lines.append(re.sub(r"^\s*>\s?", "", lines[i], count=1))
                i += 1
            inner = "\n".join(_render_inline(q) for q in quote_lines)
            if len(inner) > 320:
                out.append(f"<blockquote expandable>{inner}</blockquote>")
            else:
                out.append(f"<blockquote>{inner}</blockquote>")
            continue

        bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if bullet:
            indent = "  " * (len(bullet.group(1).expandtabs(2)) // 2)
            out.append(f"{indent}• {_render_inline(bullet.group(2))}")
            i += 1
            continue

        numbered = re.match(r"^(\s*)(\d+)[.)]\s+(.*)$", line)
        if numbered:
            out.append(f"{numbered.group(1)}{numbered.group(2)}. {_render_inline(numbered.group(3))}")
            i += 1
            continue

        out.append(_render_inline(line))
        i += 1

    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n")


def markdown_to_telegram_html(text: str) -> str:
    """Конвертирует markdown в HTML, поддерживаемый Telegram."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    parts: list[str] = []
    pos = 0
    for match in CODE_FENCE_RE.finditer(text):
        before = _render_text_segment(text[pos:match.start()])
        if before:
            parts.append(before)
        lang = _safe_lang((match.group(1) or "").strip().lower())
        code = match.group(2).strip("\n")
        cls = f' class="language-{lang}"' if lang else ""
        parts.append(f"<pre><code{cls}>{html.escape(code, quote=False)}</code></pre>")
        pos = match.end()
    tail = _render_text_segment(text[pos:])
    if tail:
        parts.append(tail)
    return "\n".join(p for p in parts if p).strip()


# ───────────────────────── Разбиение длинных ответов ─────────────────────────

def _fence(lang: str, code: str) -> str:
    return f"```{lang}\n{code}\n```" if lang else f"```\n{code}\n```"


def _split_text_units(text: str, limit: int) -> list[str]:
    units: list[str] = []
    text = text.strip("\n")
    if not text.strip():
        return units
    for para in re.split(r"\n{2,}", text):
        para = para.strip("\n")
        if not para.strip():
            continue
        if len(para) <= limit:
            units.append(para)
            continue
        cur = ""
        for raw_line in para.split("\n"):
            line = raw_line
            while len(line) > limit:
                if cur:
                    units.append(cur)
                    cur = ""
                units.append(line[:limit])
                line = line[limit:]
            candidate = line if not cur else cur + "\n" + line
            if len(candidate) > limit:
                if cur:
                    units.append(cur)
                cur = line
            else:
                cur = candidate
        if cur:
            units.append(cur)
    return units


def _to_units(text: str, limit: int) -> list[str]:
    units: list[str] = []
    pos = 0
    for match in CODE_FENCE_RE.finditer(text):
        units.extend(_split_text_units(text[pos:match.start()], limit))
        lang = (match.group(1) or "").strip()
        code = match.group(2).rstrip("\n")
        block = _fence(lang, code)
        if len(block) <= limit:
            units.append(block)
        else:
            avail = max(200, limit - len(lang) - 10)
            cur_lines: list[str] = []
            cur_len = 0

            def flush() -> None:
                nonlocal cur_lines, cur_len
                if cur_lines:
                    units.append(_fence(lang, "\n".join(cur_lines)))
                    cur_lines = []
                    cur_len = 0

            for raw_line in code.split("\n"):
                line = raw_line
                while len(line) > avail:
                    flush()
                    units.append(_fence(lang, line[:avail]))
                    line = line[avail:]
                extra = len(line) + (1 if cur_lines else 0)
                if cur_lines and cur_len + extra > avail:
                    flush()
                    extra = len(line)
                cur_lines.append(line)
                cur_len += extra
            flush()
        pos = match.end()
    units.extend(_split_text_units(text[pos:], limit))
    return units


def _pack_units(units: list[str], limit: int) -> list[str]:
    chunks: list[str] = []
    cur = ""
    for unit in units:
        if not unit.strip():
            continue
        candidate = unit if not cur else cur + "\n\n" + unit
        if not cur or len(candidate) <= limit:
            cur = candidate
        else:
            chunks.append(cur)
            cur = unit
    if cur:
        chunks.append(cur)
    return chunks


def _fit_html(chunk: str, html_limit: int) -> list[str]:
    if not chunk:
        return []
    if len(markdown_to_telegram_html(chunk)) <= html_limit:
        return [chunk]
    lines = chunk.split("\n")
    if len(lines) > 1:
        total = sum(len(line) + 1 for line in lines)
        acc = 0
        idx = 1
        for i, line in enumerate(lines[:-1], 1):
            acc += len(line) + 1
            idx = i
            if acc >= total / 2:
                break
        left = "\n".join(lines[:idx])
        right = "\n".join(lines[idx:])
        if left.strip() and right.strip():
            return _fit_html(left, html_limit) + _fit_html(right, html_limit)
    mid = max(1, len(chunk) // 2)
    if mid >= len(chunk):
        return [chunk]
    return _fit_html(chunk[:mid], html_limit) + _fit_html(chunk[mid:], html_limit)


def split_markdown_for_telegram(text: str, html_limit: int = 3900, raw_limit: int = 3200) -> list[str]:
    """Разбивает markdown на куски, каждый из которых безопасно влезает в сообщение Telegram."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    units = _to_units(text, raw_limit)
    chunks = _pack_units(units, raw_limit)
    result: list[str] = []
    for chunk in chunks:
        result.extend(_fit_html(chunk, html_limit))
    return [r.strip() for r in result if r.strip()]
