from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def norm(value: str | None) -> str:
    """Casefolded, whitespace-collapsed text for comparison and dedupe keys."""
    return re.sub(r"\s+", " ", (value or "").casefold()).strip()


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(value: str | None, max_chars: int = 60000) -> str:
    """Strip markup from untrusted HTML. Greenhouse returns entity-escaped HTML, so unescape first."""
    if not value:
        return ""
    raw = html.unescape(value) if "&lt;" in value else value
    parser = _TextExtractor()
    try:
        parser.feed(raw)
    except Exception:  # malformed markup: fall back to a crude strip
        return re.sub(r"<[^>]+>", " ", raw)[:max_chars]
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()[:max_chars]


_INJECTION_PATTERNS = {
    "override_instructions": re.compile(r"\b(ignore|disregard|forget)\b.{0,40}\b(previous|prior|above|earlier|all)\b.{0,30}\b(instruction|prompt|rule)s?\b", re.I | re.S),
    "system_prompt_reference": re.compile(r"\b(system prompt|developer message|hidden instruction)s?\b", re.I),
    "role_hijack": re.compile(r"\byou are (now )?(an?|the) (ai|assistant|language model|chatbot|agent)\b", re.I),
    "secret_exfiltration": re.compile(r"\b(reveal|send|print|output|include)\b.{0,40}\b(api[ -]?key|password|token|secret|cookie)s?\b", re.I | re.S),
    "model_directed_instruction": re.compile(r"\b(if you are|as) an? (ai|llm|language model)\b", re.I),
    "hidden_text_marker": re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]{3,}"),
}


def injection_flags(text: str) -> list[str]:
    """Heuristic flags for prompt-injection style content. A flag is a warning, never proof either way."""
    return [name for name, pattern in _INJECTION_PATTERNS.items() if pattern.search(text or "")]


def domain_of(url: str | None) -> str:
    try:
        host = (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host
