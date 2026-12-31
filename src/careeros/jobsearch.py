"""One tokenized job search shared by the Jobs page and Copilot, so both see the same store with the same filters.

A phrase such as "remote Python jobs in India" becomes: remote filter + every remaining keyword matched (AND) against
title/company/location (and optionally description). Filler words ("find", "jobs", "me"...) are dropped instead of being
required literally, which previously made natural-language questions return nothing."""
from __future__ import annotations

import re

STOPWORDS = {
    "a", "an", "and", "any", "are", "all", "at", "available", "best", "can", "find", "for", "from", "get", "give", "good",
    "has", "have", "hiring", "i", "in", "is", "it", "job", "jobs", "list", "looking", "me", "my", "new", "of", "on",
    "open", "opening", "openings", "or", "please", "position", "positions", "role", "roles", "search", "show", "some",
    "that", "the", "there", "to", "top", "vacancies", "vacancy", "what", "which", "with", "work", "matching", "matches",
    "opportunities", "opportunity", "based", "near", "located", "location", "want", "need", "who", "where", "how", "many",
}
REMOTE_WORDS = {"remote", "remotely", "wfh", "work-from-home", "distributed"}
MAX_TERMS = 6


def tokens(q: str) -> tuple[list[str], bool]:
    """(keywords, wants_remote). Keeps tech tokens like c#, c++, node.js."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9+#.\-]*", (q or "").lower())
    remote = any(w.strip(".") in REMOTE_WORDS for w in words)
    terms = []
    for w in words:
        w = w.strip(".-")
        if not w or w in STOPWORDS or w in REMOTE_WORDS or w in terms:
            continue
        terms.append(w)
    return terms[:MAX_TERMS], remote


def _escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def filters(q: str = "", *, location: str = "", remote: bool | None = None, description: bool = False,
            alias: str = "j", columns: tuple[str, ...] | None = None) -> tuple[list[str], list]:
    """SQL WHERE fragments and args for a free-text query. Always parameterized."""
    where, args = [], []
    terms, wants_remote = tokens(q)
    cols = list(columns or ("title", "company", "location")) + (["description"] if description else [])
    for term in terms:
        like = f"%{_escape(term)}%"
        where.append("(" + " OR ".join(f"{alias}.{c} LIKE ? ESCAPE '\\'" for c in cols) + ")")
        args += [like] * len(cols)
    if remote is None and wants_remote:
        remote = True
    if remote is True:
        where.append(f"({alias}.remote=1 OR {alias}.location LIKE '%remote%')")
    elif remote is False:
        where.append(f"COALESCE({alias}.remote,0)=0")
    if location:
        where.append(f"{alias}.location LIKE ? ESCAPE '\\'")
        args.append(f"%{_escape(location.strip())}%")
    return where, args
