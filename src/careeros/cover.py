from __future__ import annotations

import io
import json

from docx import Document
from docx.shared import Pt

from .autopilot import profile_name
from .db import Database
from .matching import LEVEL_CREDIT, display, mentions
from .profile import DATE_RANGE
from .resume import validate_resume
from .util import now_iso, sha256_text
from . import tenancy


def _first_line(body: str) -> str:
    return next((l.strip() for l in (body or "").splitlines() if l.strip() and not l.startswith("Technologies:")), "")


def build_cover_letter(db: Database, job: dict) -> dict:
    """A short letter whose every claim is a verified fact, quoted verbatim and cited for validation.

    Only the greeting, the role/company line and the sign-off are template text; they make no claims about the candidate.
    """
    text = f"{job['title']}\n{job['description']}"
    facts = db.query("SELECT * FROM candidate_facts WHERE owner_id=current_owner() AND status='verified'")
    skills = sorted((f for f in facts if f["kind"] == "skill" and mentions(text, f["subject"])),
                    key=lambda f: -LEVEL_CREDIT.get(f["level"], 0.3))

    def relevance(f: dict) -> int:
        return sum(1 for s in skills if mentions(f"{f['subject']} {f['body']}", s["subject"]))

    claims = []
    for f in sorted((f for f in facts if f["kind"] == "experience"), key=lambda f: (-relevance(f), f["end_date"] is not None))[:2]:
        lines = [l.strip() for l in f["body"].splitlines() if l.strip()]
        lines.sort(key=lambda l: -sum(1 for s in skills if mentions(l, s["subject"])))
        if lines:
            role = DATE_RANGE.sub("", f["subject"]).strip(" -–—,|") or f["subject"]
            claims.append({"text": f"As {role}: {lines[0].rstrip('.')}.", "fact_ids": [f["id"]]})
    project = max((f for f in facts if f["kind"] == "project"), key=relevance, default=None)
    if project and relevance(project) and _first_line(project["body"]):
        claims.append({"text": f"In my project {project['subject']}: {_first_line(project['body']).rstrip('.')}.",
                       "fact_ids": [project["id"]]})
    if skills:
        names = [display(s["subject"]) for s in skills[:6]]
        listed = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
        claims.append({"text": f"The skills from this posting that I can evidence include {listed}.",
                       "fact_ids": [s["id"] for s in skills[:6]]})
    company = job.get("company") or "your team"
    return {
        "greeting": f"Dear {job.get('company') + ' ' if job.get('company') else ''}Hiring Team,",
        "opening": f"I am applying for the {job['title']} role at {company}.",
        "paragraphs": claims,
        "closing": "Thank you for your time. I would welcome the chance to discuss the role.",
        "signature": profile_name(db),
    }


def validate_cover_letter(db: Database, content: dict) -> dict:
    result = validate_resume(db, {"sections": [{"title": "letter", "bullets": content.get("paragraphs", [])}]})
    if not content.get("paragraphs"):
        result["valid"] = False
        result["problems"].append({"where": "letter", "code": "no_claims",
                                   "message": "no verified experience, project, or skill matches this posting"})
    return result


def save_cover_letter(db: Database, job_id: int, actor: str) -> dict:
    job = db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise ValueError("job not found")
    return _store(db, job_id, build_cover_letter(db, job), actor)


def _store(db: Database, job_id: int, content: dict, actor: str) -> dict:
    check = validate_cover_letter(db, content)
    body = json.dumps(content, sort_keys=True)
    with db.tx() as conn:
        cid = conn.execute("INSERT INTO cover_letters (job_id, content, validation, valid, content_hash, created_at) "
                           "VALUES (?,?,?,?,?,?)", (job_id, body, json.dumps(check), int(check["valid"]),
                                                    sha256_text(body), now_iso())).lastrowid
        db.audit(actor, "cover_letter.save", "cover_letter", cid, json.dumps({"valid": check["valid"],
                                                                             "polished_by": content.get("polished_by")}), conn)
    return {"id": cid, "content": content, "text": render_cover_letter(content), **check}


POLISH_SYSTEM = (
    "You edit one sentence from a job applicant's cover letter so it reads naturally and confidently in first person. "
    "Keep every fact, name, number, and skill exactly as given. Do not add facts, numbers, skills, employers, titles, "
    "team sizes, outcomes, or any claim that is not already in the sentence. Reply with the rewritten sentence only."
)


def polish_cover_letter(db: Database, vault, cid: int, actor: str) -> dict:
    """Optional AI rewrite of each claim. A rewrite is kept only if it still passes evidence validation and stays
    close in length; otherwise the verified original sentence is used. The model never sees the job posting."""
    from .llm import complete

    row = db.one("SELECT job_id, content FROM cover_letters WHERE owner_id=current_owner() AND id=?", (cid,))
    if not row:
        raise ValueError("cover letter not found")
    content = json.loads(row["content"])
    paragraphs, changed, kept, model = [], 0, 0, None
    for p in content.get("paragraphs", []):
        out = complete(db, vault, POLISH_SYSTEM, p["text"], purpose="cover_letter_polish")
        model = out["model"]
        text = out["text"].strip().strip('"').strip()
        candidate = {"text": text[:1000], "fact_ids": p["fact_ids"]}
        ok = (text and len(text) <= len(p["text"]) * 1.5 + 40 and "\n" not in text
              and validate_resume(db, {"sections": [{"bullets": [candidate]}]})["valid"])
        paragraphs.append(candidate if ok else p)
        changed, kept = changed + bool(ok), kept + (not ok)
    saved = _store(db, row["job_id"], {**content, "paragraphs": paragraphs, "polished_by": model}, actor)
    return {**saved, "changed": changed, "kept_original": kept}


def render_cover_letter(content: dict) -> str:
    body = " ".join(p["text"] for p in content.get("paragraphs", []))
    return "\n\n".join(x for x in (content.get("greeting"), content.get("opening"), body, content.get("closing"),
                                   "Sincerely,\n" + (content.get("signature") or "")) if x)


def cover_letter_docx(content: dict) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(11)
    for block in render_cover_letter(content).split("\n\n"):
        doc.add_paragraph(block)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
