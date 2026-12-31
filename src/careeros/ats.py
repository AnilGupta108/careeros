"""Explainable ATS-style resume report.

This is an approximation: no applicant-tracking vendor publishes its scoring. Keyword checks run on the text
re-extracted from the rendered PDF, i.e. what a parser actually sees, not on the editor's copy.
"""
from __future__ import annotations

import json
import re

from . import resume_render as rr
from .db import Database
from .matching import ALIASES, canon, display, job_terms, mentions
from .profile import DATE_RANGE, EMAIL, GITHUB, LINKEDIN

# Lenient on purpose: "+91 98765 43210" and "(415) 555-0100" are both phone numbers to a recruiter.
PHONE = re.compile(r"(?<![\w@])\+?\(?\d[\d\s().-]{6,16}\d(?!\w)")

# A resume under MIN_WORDS reads as thin to recruiters and parsers, so depth is scored (a full score at MIN_WORDS or more).
MIN_WORDS = 360
WEIGHTS = {"keyword_match": 36, "skills_coverage": 13, "title_match": 13, "section_completeness": 13,
           "date_consistency": 5, "parse_integrity": 10, "content_depth": 10}
LABELS = {"keyword_match": "Keyword match", "skills_coverage": "Skills coverage", "title_match": "Job title match",
          "section_completeness": "Sections", "date_consistency": "Dates", "parse_integrity": "Parse integrity",
          "content_depth": "Content depth"}
NICE_RE = re.compile(r"\b(nice[ -]to[ -]haves?|preferred qualifications|preferred skills|bonus points|good to have|pluses|bonus)\b", re.I)
TITLE_STOP = {"and", "the", "of", "for", "with", "to", "in", "at", "remote", "hybrid", "onsite", "sr", "jr", "i", "ii",
              "iii", "iv", "m", "f", "d", "x", "full", "time", "part", "contract", "india"}

WEAK_OPENERS = {
    "responsible for": "Owned", "was responsible for": "Owned", "worked on": "Contributed to",
    "was involved in": "Contributed to", "involved in": "Contributed to", "participated in": "Contributed to",
    "assisted with": "Supported", "assisted in": "Supported", "helped with": "Supported", "tasked with": "Owned",
    "in charge of": "Led", "duties included": "Delivered",
}
GERUNDS = {
    "building": "Built", "developing": "Developed", "managing": "Managed", "designing": "Designed", "creating": "Created",
    "maintaining": "Maintained", "implementing": "Implemented", "leading": "Led", "writing": "Wrote", "testing": "Tested",
    "running": "Ran", "coordinating": "Coordinated", "supporting": "Supported", "analyzing": "Analyzed",
    "analysing": "Analysed", "deploying": "Deployed", "automating": "Automated", "migrating": "Migrated",
    "optimizing": "Optimized", "optimising": "Optimised", "monitoring": "Monitored", "improving": "Improved",
    "delivering": "Delivered", "documenting": "Documented", "integrating": "Integrated", "reviewing": "Reviewed",
    "mentoring": "Mentored", "training": "Trained", "planning": "Planned", "handling": "Handled", "setting up": "Set up",
    "preparing": "Prepared", "reporting": "Reported", "researching": "Researched", "launching": "Launched",
}
CLICHES = ["results-driven", "results driven", "team player", "hard-working", "hardworking", "go-getter", "detail-oriented",
           "self-starter", "synergy", "think outside the box", "proven track record", "rockstar", "ninja", "guru",
           "dynamic individual", "passionate about", "go-to person", "best of breed", "value add"]
PRONOUN_START = re.compile(r"^(?:i|we|my|our)\b[\s,]*", re.I)
PRONOUN_ANY = re.compile(r"\b(?:I|me|my|we|our)\b")
STRONG_HINT = re.compile(r"^[A-Z][a-z]+(?:ed|t)\b")
DATE_STYLES = [("Mon YYYY", re.compile(r"^[A-Z][a-z]{2}\.? \d{4}$")), ("Month YYYY", re.compile(r"^[A-Z][a-z]{3,} \d{4}$")),
               ("YYYY", re.compile(r"^\d{4}$")), ("MM/YYYY", re.compile(r"^\d{1,2}/\d{4}$"))]


def depth_score(text: str) -> float:
    return round(min(100.0, 100.0 * len((text or "").split()) / MIN_WORDS), 1)


def band(score: float | None) -> str:
    if score is None:
        return "unscored"
    return "excellent" if score >= 90 else "good" if score >= 75 else "fair" if score >= 60 else "needs work"


def job_keywords(db: Database, job: dict | None) -> dict:
    """Required vs nice-to-have terms: built-in vocabulary split at a 'nice to have' heading, plus cached AI analysis."""
    if not job:
        return {"required": [], "nice": []}
    desc = job.get("description") or ""
    m = NICE_RE.search(desc)
    before, after = (desc[:m.start()], desc[m.start():]) if m else (desc, "")
    required = job_terms(f"{job.get('title', '')}\n{before}")
    seen = {canon(t) for t in required}
    nice = []
    for t in job_terms(after):
        if canon(t) not in seen:
            seen.add(canon(t))
            nice.append(t)
    row = db.one("SELECT analysis FROM job_analysis WHERE job_id=?", (job["id"],)) if job.get("id") else None
    if row:
        try:
            analysis = json.loads(row["analysis"])
        except ValueError:
            analysis = {}
        for key, bucket in (("must_have_skills", required), ("nice_to_have_skills", nice)):
            for raw in (analysis.get(key) or [])[:25]:
                term = re.sub(r"\s+", " ", str(raw)).strip().lower()
                if 1 < len(term) <= 40 and canon(term) not in seen and mentions(desc + " " + job.get("title", ""), term):
                    seen.add(canon(term))
                    bucket.append(term)
    return {"required": required, "nice": nice}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9+#.]+", (text or "").lower()) if w not in TITLE_STOP and len(w) > 1}


def clean_title(title: str) -> str:
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", title or "")
    t = re.split(r"\s[-–—|/]\s|,", t)[0]
    return re.sub(r"\s+", " ", t).strip()


def title_score(job_title: str, layout: dict) -> float | None:
    t = clean_title(job_title).lower()
    if not t:
        return None
    entry_titles = [e["title"].lower() for b in layout["blocks"] for e in b["entries"] if e.get("title")]
    if t in (layout.get("summary") or "").lower():
        return 100.0
    if any(t in et for et in entry_titles):
        return 75.0
    want = _words(t)
    if not want:
        return None
    have = _words(" ".join([layout.get("summary") or ""] + entry_titles))
    return round(50.0 * len(want & have) / len(want), 1)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _date_style(value: str) -> str | None:
    value = value.strip()
    for name, rx in DATE_STYLES:
        if rx.match(value):
            return name
    return None


def bullet_issues(text: str) -> list[str]:
    issues = []
    lowered = text.strip().lower()
    words = len(text.split())
    if any(lowered.startswith(w) for w in WEAK_OPENERS):
        issues.append("weak_opener")
    if PRONOUN_START.match(text.strip()) or PRONOUN_ANY.search(text):
        issues.append("pronoun")
    if words > 40:
        issues.append("too_long")
    elif words < 5:
        issues.append("too_short")
    if any(c in lowered for c in CLICHES):
        issues.append("cliche")
    return issues


def _checks(layout: dict, text: str, pages: int | None, kw: dict) -> tuple[list[dict], dict]:
    bullets = [b for blk in layout["blocks"] for e in blk["entries"] for b in e["bullets"]]
    checks: list[dict] = []

    def add(cid: str, level: str, label: str, detail: str = "") -> None:
        checks.append({"id": cid, "level": level, "label": label, "detail": detail})

    if pages is not None:
        add("pages", "ok" if pages == 1 else "warn" if pages == 2 else "bad", f"{pages} page{'s' if pages != 1 else ''}",
            "One page is ideal under ~8 years of experience; two is fine for senior roles." if pages > 1 else "Fits on one page.")
    joined_contacts = " ".join(layout["contacts"])
    for label, rx in (("Email", EMAIL), ("Phone", PHONE), ("LinkedIn", LINKEDIN), ("GitHub", GITHUB)):
        found = bool(rx.search(joined_contacts))
        add(f"contact_{label.lower()}", "ok" if found else ("bad" if label == "Email" else "warn"),
            f"{label} {'present' if found else 'missing'}", "" if found else "Add it in Profile & facts and verify it.")
    weak = sum("weak_opener" in bullet_issues(b) for b in bullets)
    pron = sum("pronoun" in bullet_issues(b) for b in bullets)
    long_ = sum("too_long" in bullet_issues(b) for b in bullets)
    cliche_hits = sorted({c for c in CLICHES if c in (layout.get("summary", "") + " " + " ".join(bullets)).lower()})
    add("verbs", "ok" if not weak else "warn", "Strong action verbs" if not weak else f"{weak} bullet(s) open weakly",
        "" if not weak else "Start bullets with a verb such as Built, Led, Shipped.")
    add("pronouns", "ok" if not pron else "warn", "No first-person pronouns" if not pron else f"{pron} bullet(s) use I/we/my")
    add("length", "ok" if not long_ else "warn", "Bullet length is scannable" if not long_ else f"{long_} bullet(s) over 40 words")
    add("cliches", "ok" if not cliche_hits else "warn", "No clichés" if not cliche_hits else "Clichés: " + ", ".join(cliche_hits))
    seen, dups = set(), 0
    for b in bullets:
        key = re.sub(r"\W+", " ", b.lower()).strip()
        dups += key in seen
        seen.add(key)
    add("duplicates", "ok" if not dups else "warn", "No duplicate bullets" if not dups else f"{dups} duplicate bullet(s)")
    styles = set()
    for blk in layout["blocks"]:
        if blk.get("heading", "").lower().startswith("education"):
            continue
        for e in blk["entries"]:
            for part in re.split(r"\s*(?:-|–|—|to)\s*", e.get("dates") or ""):
                st = _date_style(part) if part and part.lower() not in ("present", "current", "now") else None
                if st:
                    styles.add(st)
    add("date_format", "ok" if len(styles) <= 1 else "warn", "Consistent date format" if len(styles) <= 1 else
        "Mixed date formats: " + ", ".join(sorted(styles)))
    stuffing = [display(t) for t in kw["required"] + kw["nice"] if len(re.findall(re.escape(t), text, re.I)) > 8]
    add("stuffing", "ok" if not stuffing else "warn", "No keyword stuffing" if not stuffing else "Repeated often: " + ", ".join(stuffing),
        "" if not stuffing else "Recruiters and some parsers penalise unnatural repetition.")
    raw = " ".join([layout.get("name", ""), joined_contacts, layout.get("summary", ""), " ".join(bullets)])
    non_latin = any(ord(ch) > 255 and ch not in "–—‘’“”•…€" for ch in raw)
    if non_latin:
        add("glyphs", "warn", "Non-Latin characters", "The PDF uses standard fonts; non-Latin text shows as '?'. Use DOCX for those.")
    quantified = sum(bool(re.search(r"\d", b)) for b in bullets)
    words = len(text.split())
    if words < MIN_WORDS:
        add("words", "warn", f"{words} words · aim for {MIN_WORDS}+", f"Add {MIN_WORDS - words} more words of real detail: more bullets, projects or skills from your verified facts.")
    else:
        add("words", "ok", f"{words} words")
    stats = {"pages": pages, "words": words, "bullets": len(bullets), "quantified": quantified,
             "avg_bullet_words": round(sum(len(b.split()) for b in bullets) / len(bullets), 1) if bullets else 0}
    return checks, stats


def score(db: Database, job: dict | None, content: dict, tid: str | None = None, fast: bool = False,
          layout_override: dict | None = None) -> dict:
    layout = layout_override if layout_override is not None else rr.build_layout(db, content)
    kw = job_keywords(db, job)
    pages = None
    if fast:
        text, dtext = rr.render_text(layout, tid), None
    else:
        text, pages = rr.pdf_text(rr.render_pdf(layout, tid))
        dtext = rr.docx_text(rr.render_docx(layout, tid))
    req, nice = kw["required"], kw["nice"]
    weights = [(t, 1.0, True) for t in req] + [(t, 0.5, False) for t in nice]
    matched = [t for t, _, _ in weights if mentions(text, t)]
    total = sum(w for _, w, _ in weights)
    comps: dict[str, float | None] = {
        "keyword_match": round(100 * sum(w for t, w, _ in weights if t in matched) / total, 1) if total else None}
    skills_text = ", ".join(layout["skills"])
    comps["skills_coverage"] = round(100 * sum(mentions(skills_text, t) for t in req) / len(req), 1) if req else None
    comps["title_match"] = title_score(job.get("title", ""), layout) if job else None
    headings = [b["heading"].lower() for b in layout["blocks"]]
    present = {"contact": bool(EMAIL.search(" ".join(layout["contacts"]))), "summary": bool(layout.get("summary")),
               "skills": bool(layout["skills"]), "experience": "experience" in headings,
               "education": any(h.startswith("education") for h in headings)}
    comps["section_completeness"] = round(100 * sum(present.values()) / len(present), 1)
    comps["content_depth"] = depth_score(text)
    exp = [e for b in layout["blocks"] if b["heading"] == "Experience" for e in b["entries"]]
    comps["date_consistency"] = round(100 * sum(bool(e["dates"]) for e in exp) / len(exp), 1) if exp else None
    integrity: list[dict] = []
    if not fast:
        squashed, dsquashed = _squash(text), _squash(dtext)
        name = layout.get("name") or ""
        if name:
            integrity.append({"label": "Name readable", "ok": _squash(name) in squashed})
        for c in layout["contacts"]:
            integrity.append({"label": f"Contact '{c}' readable", "ok": _squash(c) in squashed})
        for b in layout["blocks"]:
            integrity.append({"label": f"Heading '{b['heading']}' readable", "ok": _squash(b["heading"]) in squashed})
        plain = rr.render_text(layout, tid)
        lost = [t for t in req + nice if mentions(plain, t) and not mentions(text, t)]
        integrity.append({"label": "Keywords survive PDF parsing", "ok": not lost, "detail": ", ".join(display(t) for t in lost)})
        dlost = [t for t in req + nice if mentions(plain, t) and not mentions(dtext, t)]
        integrity.append({"label": "Keywords survive DOCX parsing", "ok": not dlost, "detail": ", ".join(display(t) for t in dlost)})
        if name:
            integrity.append({"label": "DOCX name readable", "ok": _squash(name) in dsquashed})
        comps["parse_integrity"] = round(100 * sum(i["ok"] for i in integrity) / len(integrity), 1) if integrity else None
    else:
        comps["parse_integrity"] = None
    scored = {k: v for k, v in comps.items() if v is not None}
    denom = sum(WEIGHTS[k] for k in scored)
    total_score = round(sum(WEIGHTS[k] * v for k, v in scored.items()) / denom, 1) if denom else None
    checks, stats = _checks(layout, text, pages, kw)
    return {
        "score": total_score, "band": band(total_score), "approximate": True, "template": tid or "jake",
        "components": [{"id": k, "label": LABELS[k], "weight": WEIGHTS[k], "score": comps[k]} for k in WEIGHTS],
        "keywords": {"required": req, "nice": nice}, "matched": matched,
        "missing": [{"term": t, "display": display(t), "required": r} for t, _, r in weights if t not in matched],
        "sections_present": present, "integrity": integrity, "checks": checks, "stats": stats,
    }


KNOWN_HEADINGS = ["SUMMARY", "PROFESSIONAL SUMMARY", "SKILLS", "TECHNICAL SKILLS", "CORE COMPETENCIES", "STACK",
                  "EXPERIENCE", "WORK EXPERIENCE", "PROJECTS", "EDUCATION", "CERTIFICATIONS", "ADDITIONAL"]


def parse_like_ats(text: str, kw: dict) -> dict:
    """What a simple résumé parser extracts from plain text."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    first = lambda rx: (rx.search(text).group(0) if rx.search(text) else "")
    sections = [l for l in lines if l.upper() == l and l.upper().rstrip(":") in KNOWN_HEADINGS]
    keywords = []
    for t in kw["required"] + kw["nice"]:
        forms = sorted({t, canon(t), *ALIASES.get(canon(t), [])}, key=len, reverse=True)
        count = sum(len(re.findall(r"(?<![A-Za-z0-9+#])" + re.escape(f) + r"(?![A-Za-z0-9+#])", text, re.I)) for f in forms)
        keywords.append({"term": t, "display": display(t), "required": t in kw["required"], "found": mentions(text, t),
                         "count": count, "forms": forms})
    return {"fields": {"name": lines[0] if lines else "", "email": first(EMAIL), "phone": first(PHONE),
                       "linkedin": first(LINKEDIN), "github": first(GITHUB)},
            "sections": sections, "dates": [m.group(0) for m in DATE_RANGE.finditer(text)][:30], "keywords": keywords}


def recruiter_view(db: Database, job: dict | None, content: dict, tid: str | None = None) -> dict:
    layout = rr.build_layout(db, content)
    text, pages = rr.pdf_text(rr.render_pdf(layout, tid))
    return {"text": text, "pages": pages, "template": tid or "jake", **parse_like_ats(text, job_keywords(db, job))}


def score_plain(db: Database, job: dict | None, text: str) -> dict:
    """Score any pasted resume text (no layout model): keywords, sections, contacts, dates."""
    kw = job_keywords(db, job)
    parsed = parse_like_ats(text, kw)
    req, nice = kw["required"], kw["nice"]
    total = len(req) + 0.5 * len(nice)
    got = sum(1 for t in req if mentions(text, t)) + 0.5 * sum(1 for t in nice if mentions(text, t))
    upper = [s.upper() for s in parsed["sections"]]
    present = {"contact": bool(parsed["fields"]["email"]), "summary": any("SUMMARY" in s for s in upper),
               "skills": any(s in ("SKILLS", "TECHNICAL SKILLS", "CORE COMPETENCIES", "STACK") for s in upper),
               "experience": any("EXPERIENCE" in s for s in upper), "education": "EDUCATION" in upper}
    comps = {"keyword_match": round(100 * got / total, 1) if total else None,
             "section_completeness": round(100 * sum(present.values()) / 5, 1),
             "date_consistency": 100.0 if parsed["dates"] else 0.0, "content_depth": depth_score(text)}
    t = clean_title((job or {}).get("title", "")).lower()
    comps["title_match"] = (100.0 if t and t in text.lower() else round(50.0 * len(_words(t) & _words(text)) / len(_words(t)), 1)
                            if t and _words(t) else None)
    scored = {k: v for k, v in comps.items() if v is not None}
    denom = sum(WEIGHTS[k] for k in scored)
    s = round(sum(WEIGHTS[k] * v for k, v in scored.items()) / denom, 1) if denom else None
    return {"score": s, "band": band(s), "approximate": True,
            "components": [{"id": k, "label": LABELS[k], "weight": WEIGHTS[k], "score": v} for k, v in comps.items()],
            "missing": [k for k in parsed["keywords"] if not k["found"]], "sections_present": present, **parsed}
