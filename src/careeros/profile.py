from __future__ import annotations

import re

from .db import Database
from .matching import SKILL_VOCAB, canon, mentions
from .util import now_iso
from . import tenancy

MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE_VALUE = rf"(?:{MONTH}\.?\s+)?(?:19|20)\d{{2}}"
DATE_RANGE = re.compile(rf"({DATE_VALUE})\s*(?:-|–|—|to)\s*({DATE_VALUE}|present|current|now)", re.I)
DEGREE = re.compile(r"\b(bachelor|master|b\.?\s?sc|m\.?\s?sc|ph\.?d|b\.?\s?tech|m\.?\s?tech|mba|diploma|b\.?e\.?|degree)\b", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s().-]*)?(?:\(?\d{2,5}\)?[\s().-]*)?\d{6,12}(?!\w)")
LINKEDIN = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9._%-]+", re.I)
GITHUB = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9-]+", re.I)
SECTION = re.compile(r"^(?:professional summary|summary|work experience|experience|projects|technical skills|skills|education)\s*:?\s*$", re.I)
PROJECT_DATE = re.compile(rf"({DATE_VALUE})\s*$", re.I)
NAME_LINE = re.compile(r"[^\W\d_]+(?:[ .'-]+[^\W\d_]+){1,3}", re.UNICODE)
ROLE_WORDS = {"analyst", "architect", "consultant", "developer", "engineer", "intern", "lead", "manager",
              "researcher", "scientist", "senior", "specialist", "staff", "principal"}


def _header(lines: list[str]) -> str:
    end = next((i for i, line in enumerate(lines) if SECTION.fullmatch(line.strip())), len(lines))
    return "\n".join(lines[:end])


def _is_education_block(lines: list[str], start: int, header: str) -> bool:
    previous = next((lines[i].strip().rstrip(":").casefold() for i in range(start - 1, -1, -1) if lines[i].strip()), "")
    return previous in {"education", "education & credentials", "academic background"} or bool(DEGREE.search(header))


def extract(text: str) -> dict:
    """Deterministic resume parsing into *proposed* facts. Every proposal carries the source line as evidence."""
    lines = [l.rstrip() for l in text.replace("\r", "").split("\n")]
    proposals: list[dict] = []
    blocks: list[tuple[int, int]] = []
    i = 0
    while i < len(lines):
        if DATE_RANGE.search(lines[i]) and lines[i].strip():
            j = i + 1
            while (j < len(lines) and lines[j].strip() and not DATE_RANGE.search(lines[j])
                   and not SECTION.fullmatch(lines[j].strip())):
                j += 1
            blocks.append((i, j))
            i = j
        else:
            i += 1

    for start, end in blocks:
        header = lines[start].strip()
        m = DATE_RANGE.search(header)
        body = "\n".join(l.strip().lstrip("-•*· ").strip() for l in lines[start + 1:end] if l.strip())
        is_education = _is_education_block(lines, start, header)
        proposals.append({"kind": "education" if is_education else "experience",
                          "subject": header[:200], "body": body[:4000], "level": "listed" if is_education else "role",
                          "start_date": m.group(1), "end_date": None if m.group(2).lower() in ("present", "current", "now") else m.group(2),
                          "quote": "\n".join(lines[start:end])[:1500]})

    in_block = {n for s, e in blocks for n in range(s, e)}
    for n, line in enumerate(lines):
        if n not in in_block and DEGREE.search(line) and 5 < len(line.strip()) < 200:
            proposals.append({"kind": "education", "subject": line.strip(), "body": "", "level": "listed", "quote": line.strip()})

    project_lines: set[int] = set()
    project_blocks: list[tuple[int, int]] = []
    project_start: int | None = None
    in_projects = False
    for n, line in enumerate(lines + ["Technical Skills"]):
        heading = SECTION.fullmatch(line.strip())
        if heading:
            if project_start is not None:
                project_blocks.append((project_start, n))
                project_lines.update(range(project_start, n))
                in_projects = False
                project_start = None
            in_projects = line.strip().casefold().rstrip(":") == "projects"
            continue
        if not in_projects or line.lstrip().startswith(("-", "•", "*", "·")):
            continue
        date = PROJECT_DATE.search(line.strip())
        if not date:
            continue
        if project_start is not None:
            project_blocks.append((project_start, n))
            project_lines.update(range(project_start, n))
        project_start = n
    if project_start is not None:
        project_blocks.append((project_start, len(lines)))
        project_lines.update(range(project_start, len(lines)))

    for start, end in project_blocks:
        title_line = lines[start].strip()
        date = PROJECT_DATE.search(title_line)
        if not date:
            continue
        title = title_line[:date.start()].strip().rstrip("|").strip()
        parts = [part.strip() for part in title.split("|", 1)]
        body_parts = [f"Technologies: {parts[1]}"] if len(parts) == 2 and parts[1] else []
        body_parts.extend(line.strip().lstrip("-•*· ").strip() for line in lines[start + 1:end] if line.strip())
        proposals.append({
            "kind": "project",
            "subject": parts[0][:200],
            "body": "\n".join(body_parts)[:4000],
            "level": "project",
            "start_date": date.group(1),
            "end_date": None,
            "quote": "\n".join(lines[start:end])[:1500],
        })

    seen_skills = set()
    for term in SKILL_VOCAB:
        hit_line = next((n for n, l in enumerate(lines) if mentions(l, term)), None)
        if hit_line is None or term in seen_skills:
            continue
        seen_skills.add(term)
        level = "project" if hit_line in project_lines else "role" if hit_line in in_block else "listed"
        proposals.append({"kind": "skill", "subject": term, "body": "", "level": level, "quote": lines[hit_line].strip()[:500]})

    header = _header(lines)
    email = EMAIL.search(header) or EMAIL.search(text)
    if email:
        proposals.append({"kind": "contact", "subject": f"Email: {email.group(0)}", "body": "", "level": "listed", "quote": email.group(0)})
    for label, pattern in (("Phone", PHONE), ("LinkedIn", LINKEDIN), ("GitHub", GITHUB)):
        match = pattern.search(header)
        if match:
            proposals.append({"kind": "contact", "subject": f"{label}: {match.group(0)}", "body": "", "level": "listed",
                              "quote": match.group(0)})
    name = ""
    for line in header.splitlines()[:10]:
        candidate = line.strip()
        words = candidate.casefold().split()
        if (NAME_LINE.fullmatch(candidate) and 2 <= len(words) <= 4
                and not ROLE_WORDS.intersection(words)):
            name = candidate
            break
    if name:
        proposals.append({"kind": "contact", "subject": f"Name: {name}", "body": "", "level": "listed", "quote": name})
    return {"proposals": proposals, "suggested_name": name}


def import_resume(db: Database, text: str, source: str, actor: str) -> dict:
    result = extract(text)
    existing = {(f["kind"], canon(f["subject"])) for f in db.query("SELECT kind, subject FROM candidate_facts WHERE owner_id=current_owner()")}
    added = skipped = 0
    with db.tx() as conn:
        for p in result["proposals"]:
            key = (p["kind"], canon(p["subject"]))
            if key in existing:
                skipped += 1
                continue
            existing.add(key)
            fid = conn.execute("INSERT INTO candidate_facts (kind, subject, body, level, start_date, end_date, created_at) VALUES (?,?,?,?,?,?,?)",
                               (p["kind"], p["subject"], p["body"], p["level"], p.get("start_date"), p.get("end_date"), now_iso())).lastrowid
            conn.execute("INSERT INTO fact_evidence (fact_id, source, quote, created_at) VALUES (?,?,?,?)", (fid, source, p["quote"], now_iso()))
            added += 1
        if (result["suggested_name"] and not conn.execute(
                "SELECT 1 FROM user_settings WHERE owner_id=current_owner() AND key='profile.name'").fetchone()):
            tenancy.put_setting(db, "profile.name", result["suggested_name"], actor, conn=conn)
        db.audit(actor, "profile.import", "profile", source, f'{{"added": {added}, "skipped": {skipped}}}', conn)
    return {"added": added, "skipped": skipped, "name": result["suggested_name"]}
