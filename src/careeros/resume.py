from __future__ import annotations

import json
import re

from .db import Database
from .matching import ALIASES, SKILL_VOCAB, canon, display, mentions
from .util import now_iso, sha256_text
from . import tenancy

VALIDATOR_VERSION = "1"
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?%?")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUM_RE.findall(text or "")}


def validate_resume(db: Database, content: dict, projected_facts: list[dict] | None = None) -> dict:
    """Every claim must cite verified facts; numbers and known skill terms in text must be grounded in the cited facts.

    Structure: {"headline": str, "headline_fact_ids": [fact_id], "summary": {"text", "fact_ids"}, "skills": [fact_id],
                "sections": [{"title", "bullets": [{"text", "fact_ids": []}]}]}
    """
    facts = {f["id"]: f for f in db.query("SELECT * FROM candidate_facts WHERE owner_id=current_owner()")}
    facts.update({f["id"]: f for f in (projected_facts or [])})
    vocab = {canon(f["subject"]) for f in facts.values() if f["kind"] == "skill"} | set(ALIASES) | set(SKILL_VOCAB)
    problems: list[dict] = []

    def problem(where: str, code: str, msg: str) -> None:
        problems.append({"where": where, "code": code, "message": msg})

    def check_text(where: str, text: str, fact_ids: list) -> None:
        if not text.strip():
            return
        cited = []
        for fid in fact_ids or []:
            fact = facts.get(fid)
            if fact is None:
                problem(where, "unknown_fact", f"fact {fid} does not exist")
            elif fact["status"] != "verified":
                problem(where, "unverified_fact", f"fact {fid} is {fact['status']}, not verified")
            else:
                cited.append(fact)
        if not fact_ids:
            problem(where, "no_evidence", "claim cites no facts")
            return
        grounded = " \n".join(f"{f['subject']} {f['body']} {f['start_date'] or ''} {f['end_date'] or ''}" for f in cited)
        for num in sorted(_numbers(text) - _numbers(grounded)):
            problem(where, "ungrounded_number", f"number '{num}' is not in the cited facts")
        for term in sorted(vocab):
            if mentions(text, term) and not mentions(grounded, term):
                problem(where, "ungrounded_skill", f"'{term}' is mentioned but not supported by the cited facts")

    headline = content.get("headline", "")
    if headline and headline.casefold() != "resume":
        check_text("headline", headline, content.get("headline_fact_ids", []))

    summary = content.get("summary") or {}
    check_text("summary", summary.get("text", ""), summary.get("fact_ids", []))
    for fid in content.get("contact_ids", []):
        fact = facts.get(fid)
        if not fact or fact["kind"] != "contact":
            problem("contact", "bad_contact", f"{fid} is not a contact fact")
        elif fact["status"] != "verified":
            problem("contact", "unverified_fact", f"contact fact {fid} is not verified")
    for fid in content.get("skills", []):
        fact = facts.get(fid)
        if not fact or fact["kind"] != "skill":
            problem("skills", "bad_skill", f"{fid} is not a skill fact")
        elif fact["status"] != "verified":
            problem("skills", "unverified_fact", f"skill fact {fid} is not verified")
    for si, section in enumerate(content.get("sections", [])):
        if section.get("fact_id") is not None:
            fact = facts.get(section["fact_id"])
            if not fact or fact["status"] != "verified":
                problem(f"sections[{si}]", "unverified_fact", f"section fact {section['fact_id']} is not verified")
        for bi, bullet in enumerate(section.get("bullets", [])):
            check_text(f"sections[{si}].bullets[{bi}]", bullet.get("text", ""), bullet.get("fact_ids", []))
    return {"valid": not problems, "problems": problems, "validator_version": VALIDATOR_VERSION}


def render_text(db: Database, content: dict) -> str:
    facts = {f["id"]: f for f in db.query("SELECT id, subject FROM candidate_facts WHERE owner_id=current_owner()")}
    lines = [content.get("headline", "")]
    if (content.get("summary") or {}).get("text"):
        lines += ["", content["summary"]["text"]]
    skills = [display(facts[i]["subject"]) for i in content.get("skills", []) if i in facts]
    if skills:
        lines += ["", "Skills: " + ", ".join(skills)]
    for section in content.get("sections", []):
        lines += ["", section.get("title", "").upper()]
        lines += ["- " + b.get("text", "") for b in section.get("bullets", [])]
    return "\n".join(lines).strip()


def save_resume(db: Database, title: str, content: dict, job_id: int | None, actor: str) -> dict:
    result = validate_resume(db, content)
    body = json.dumps(content, sort_keys=True)
    with db.tx() as conn:
        rid = conn.execute(
            "INSERT INTO resume_versions (job_id, title, content, validation, valid, content_hash, created_at) VALUES (?,?,?,?,?,?,?)",
            (job_id, title, body, json.dumps(result), int(result["valid"]), sha256_text(body), now_iso())).lastrowid
        db.audit(actor, "resume.save", "resume", rid, json.dumps({"valid": result["valid"]}), conn)
    return {"id": rid, **result}
