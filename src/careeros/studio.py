"""Resume Studio: grounded auto-build, explainable ATS report, one-click suggestions, versions, plans and exports.

Truthfulness rule: every line comes from a verified fact (or an edit the validator accepts). A posting keyword with
no supporting fact is never added; the user can only propose it as an unverified fact to confirm in Profile.
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import io
import json
import os
import re
import zipfile

from . import ats
from . import resume_render as rr
from .db import Database
from .matching import LEVEL_CREDIT, canon, display, mentions
from .resume import save_resume, validate_resume
from .util import now_iso

PLANS: dict[str, dict] = {
    "free": {"label": "Free", "builds": 3, "edits": 10, "suggestions": 3, "apply_all": False, "ai_polish": False,
             "bulk": 0, "compare": False, "heatmap": False, "cover": False},
    "pro": {"label": "Pro", "builds": 25, "edits": 200, "suggestions": None, "apply_all": True, "ai_polish": True,
            "bulk": 5, "compare": False, "heatmap": False, "cover": False},
    "premium": {"label": "Premium", "builds": 200, "edits": 1000, "suggestions": None, "apply_all": True,
                "ai_polish": True, "bulk": 25, "compare": True, "heatmap": True, "cover": True},
}
FEATURE_LABELS = {"apply_all": "Applying several suggestions at once", "ai_polish": "AI polish", "bulk": "Bulk build",
                  "compare": "Version compare", "heatmap": "Keyword heatmap", "cover": "Matching cover letter"}
CONTACT_RANK = {"email": 0, "phone": 1, "linkedin": 2, "github": 3}
MAX_BULLETS, MAX_EXPERIENCES, MAX_PROJECTS, MAX_SKILLS = 5, 5, 3, 24
WORD_TIERS = (360, 380, 400, 420)
TARGET_WORDS = ats.MIN_WORDS + 25  # margin: the PDF text a parser reads can count slightly fewer words than the editor copy
MAX_SKILLS_EXPANDED = 40
SECTION_RANK = {"experience": 0, "project": 1, "education": 2}
POLISH_SYSTEM = ("Rewrite the resume bullet to be concise and start with a strong past-tense action verb. Keep every "
                 "fact, number, technology and name exactly; add nothing new. Reply with the bullet only, one line.")


class StudioError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# ---------- plans and limits ----------
def plan_name(db: Database, session: dict) -> str:
    row = db.one("SELECT plan FROM studio_plans WHERE username=?", (session["username"],))
    if row:
        return row["plan"]
    if session.get("role") == "admin":
        return "premium"
    default = os.environ.get("CAREEROS_DEFAULT_PLAN", "free")
    return default if default in PLANS else "free"


def _min_plan(feature: str) -> str:
    return next(p for p in rr.TIERS if PLANS[p].get(feature))


def require(db: Database, session: dict, feature: str) -> dict:
    plan = PLANS[plan_name(db, session)]
    if not plan.get(feature):
        need = PLANS[_min_plan(feature)]["label"]
        raise StudioError(402, f"{FEATURE_LABELS[feature]} needs the {need} plan. Ask an administrator to upgrade your plan.")
    return plan


def template_allowed(db: Database, session: dict, tid: str) -> bool:
    if tid not in rr.TEMPLATES:
        return False
    return rr.TIERS.index(rr.TEMPLATES[tid]["tier"]) <= rr.TIERS.index(plan_name(db, session))


def check_template(db: Database, session: dict, tid: str) -> str:
    if tid not in rr.TEMPLATES:
        raise StudioError(400, f"unknown template '{tid}'")
    if not template_allowed(db, session, tid):
        need = PLANS[rr.TEMPLATES[tid]["tier"]]["label"]
        raise StudioError(402, f"The {rr.TEMPLATES[tid]['name']} template needs the {need} plan. Ask an administrator to upgrade your plan.")
    return tid


def usage(db: Database, username: str) -> dict:
    day = now_iso()[:10]
    rows = db.query("SELECT kind, n FROM studio_usage WHERE username=? AND day=?", (username, day))
    return {"builds": 0, "edits": 0, **{r["kind"]: r["n"] for r in rows}}


def consume(db: Database, session: dict, kind: str, amount: int = 1) -> None:
    limit = PLANS[plan_name(db, session)][kind]
    day = now_iso()[:10]
    with db.tx() as conn:
        row = conn.execute("SELECT n FROM studio_usage WHERE username=? AND day=? AND kind=?", (session["username"], day, kind)).fetchone()
        used = row["n"] if row else 0
        if used + amount > limit:
            raise StudioError(429, f"Daily limit reached: {limit} {'auto-builds' if kind == 'builds' else 'edits and applies'} "
                                   f"per day on your plan. It resets at midnight UTC.")
        conn.execute("INSERT INTO studio_usage (username, day, kind, n) VALUES (?,?,?,?) ON CONFLICT(username, day, kind) "
                     "DO UPDATE SET n = n + excluded.n", (session["username"], day, kind, amount))


def plan_info(db: Database, session: dict) -> dict:
    name = plan_name(db, session)
    plan = PLANS[name]
    return {"plan": name, "label": plan["label"], "limits": plan, "usage": usage(db, session["username"]),
            "templates": [t["id"] for t in rr.template_list() if template_allowed(db, session, t["id"])],
            "plans": {k: {**v} for k, v in PLANS.items()}, "payment": "Plans are assigned by an administrator; there is no billing."}


def set_plan(db: Database, username: str, plan: str, actor: str) -> dict:
    if plan not in PLANS:
        raise StudioError(400, "plan must be free, pro or premium")
    if not db.one("SELECT 1 x FROM users WHERE username=?", (username,)):
        raise StudioError(404, "user not found")
    with db.tx() as conn:
        conn.execute("INSERT INTO studio_plans (username, plan, updated_by, updated_at) VALUES (?,?,?,?) ON CONFLICT(username) "
                     "DO UPDATE SET plan=excluded.plan, updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                     (username, plan, actor, now_iso()))
        db.audit(actor, "studio.plan", "user", username, json.dumps({"plan": plan}), conn)
    return {"username": username, "plan": plan}


# ---------- composing a resume from verified facts ----------
def _verified(db: Database) -> list[dict]:
    return db.query("SELECT * FROM candidate_facts WHERE owner_id=current_owner() AND status='verified' ORDER BY id")


def _lines(body: str) -> list[str]:
    return [l.strip().lstrip("-•*· ").strip() for l in (body or "").splitlines() if l.strip()]


def _year(*values) -> int:
    years = [int(y) for v in values if v for y in re.findall(r"(?:19|20)\d{2}", str(v))]
    return max(years) if years else 0


def _is_current(f: dict) -> bool:
    return bool(re.search(r"present|current|now", f["subject"], re.I)) or (f["start_date"] and not f["end_date"] and f["kind"] == "experience")


def _relevance(text: str, kw: dict) -> int:
    return 2 * sum(mentions(text, t) for t in kw["required"]) + sum(mentions(text, t) for t in kw["nice"])


def _skill_order(skills: list[dict], kw: dict) -> list[dict]:
    def rank(f):
        req = any(canon(f["subject"]) == canon(t) or mentions(f["subject"], t) for t in kw["required"])
        nice = any(canon(f["subject"]) == canon(t) or mentions(f["subject"], t) for t in kw["nice"])
        return (0 if req else 1 if nice else 2, -LEVEL_CREDIT.get(f["level"], 0.3), f["id"])
    return sorted(skills, key=rank)


def _contact_ids(facts: list[dict]) -> list[int]:
    rows = [f for f in facts if f["kind"] == "contact" and not f["subject"].lower().startswith("name:")]
    rows.sort(key=lambda f: (CONTACT_RANK.get(rr.contact_value(f["subject"])[0], 9), f["id"]))
    return [f["id"] for f in rows]


def compose_summary(db: Database, job: dict | None, lead: list[dict]) -> dict | None:
    if not lead:
        return None
    names = [display(f["subject"]) for f in lead[:4]]
    listed = ", ".join(names[:-1]) + (f" and {names[-1]}" if len(names) > 1 else names[0])
    title = ats.clean_title((job or {}).get("title", ""))
    ids = [f["id"] for f in lead[:4]]
    options = ([f"Targeting {title} roles. Core skills: {listed}."] if title else []) + [f"Core skills: {listed}."]
    for text in options:
        candidate = {"text": text, "fact_ids": ids}
        if validate_resume(db, {"summary": candidate})["valid"]:
            return candidate
    return None


def _section_for(f: dict, kw: dict, cap: int) -> dict:
    lines = _lines(f["body"])
    if f["kind"] == "experience":
        title, org, dates = rr.split_header(f["subject"], f["start_date"], f["end_date"])
        lines = sorted(lines, key=lambda l: -_relevance(l, kw)) or [title]
        return {"kind": "experience", "fact_id": f["id"], "title": title, "org": org, "dates": dates,
                "bullets": [{"text": l, "fact_ids": [f["id"]]} for l in lines[:cap]]}
    if f["kind"] == "project":
        meta = next((l.split(":", 1)[1].strip() for l in lines if l.lower().startswith("technologies:")), "")
        rest = sorted((l for l in lines if not l.lower().startswith("technologies:")), key=lambda l: -_relevance(l, kw))
        return {"kind": "project", "fact_id": f["id"], "title": f["subject"], "org": "", "dates": f["start_date"] or "",
                "meta": meta, "bullets": [{"text": l, "fact_ids": [f["id"]]} for l in rest[:3]]}
    title, org, dates = rr.split_header(f["subject"], f["start_date"], f["end_date"])
    return {"kind": "education", "fact_id": f["id"], "title": title, "org": org, "dates": dates,
            "bullets": [{"text": l, "fact_ids": [f["id"]]} for l in lines[:2]]}


def compose(db: Database, job: dict | None) -> dict:
    facts = _verified(db)
    kw = ats.job_keywords(db, job)
    skills = _skill_order([f for f in facts if f["kind"] == "skill"], kw)
    name_fact = next((f for f in facts if f["kind"] == "contact" and f["subject"].lower().startswith("name:")), None)
    content: dict = {"headline": rr.contact_value(name_fact["subject"])[1] if name_fact else "Resume",
                     "headline_fact_ids": [name_fact["id"]] if name_fact else [],
                     "contact_ids": _contact_ids(facts), "skills": [f["id"] for f in skills[:MAX_SKILLS]], "sections": []}
    matched = [f for f in skills if any(mentions(f["subject"], t) or canon(f["subject"]) == canon(t) for t in kw["required"] + kw["nice"])]
    summary = compose_summary(db, job, matched or skills)
    if summary:
        content["summary"] = summary
    exps = [f for f in facts if f["kind"] == "experience"]
    chosen = sorted(exps, key=lambda f: -_relevance(f"{f['subject']} {f['body']}", kw))[:MAX_EXPERIENCES]
    chosen.sort(key=lambda f: (not _is_current(f), -_year(f["end_date"], f["start_date"], f["subject"])))
    content["sections"] += [_section_for(f, kw, MAX_BULLETS) for f in chosen]
    projects = sorted((f for f in facts if f["kind"] == "project"), key=lambda f: -_relevance(f"{f['subject']} {f['body']}", kw))
    content["sections"] += [_section_for(f, kw, 3) for f in projects[:MAX_PROJECTS]]
    edu = sorted((f for f in facts if f["kind"] in ("education", "credential")), key=lambda f: -_year(f["end_date"], f["start_date"], f["subject"]))
    content["sections"] += [_section_for(f, kw, 2) for f in edu[:4]]
    _cover_missing(db, content, job, facts, kw)
    expand_content(db, content, job, facts, kw)
    return content


def _content_text(db: Database, content: dict) -> str:
    return rr.render_text(rr.build_layout(db, content))


def _evidence_for(term: str, facts: list[dict], content: dict) -> tuple[str, dict, str] | None:
    """Find verified support for a missing term: ('skill', fact, '') or ('line', fact, line)."""
    in_skills = set(content.get("skills", []))
    for f in facts:
        if f["kind"] == "skill" and f["id"] not in in_skills and (canon(f["subject"]) == canon(term) or mentions(f["subject"], term)):
            return "skill", f, ""
    present = {b["text"] for s in content.get("sections", []) for b in s.get("bullets", [])}
    for f in facts:
        if f["kind"] in ("experience", "project"):
            for line in _lines(f["body"]):
                if mentions(line, term) and line not in present and not line.lower().startswith("technologies:"):
                    return "line", f, line
    return None


def _cover_missing(db: Database, content: dict, job: dict | None, facts: list[dict], kw: dict) -> None:
    text = _content_text(db, content)
    for term in kw["required"] + kw["nice"]:
        if mentions(text, term):
            continue
        found = _evidence_for(term, facts, content)
        if not found:
            continue
        kind, fact, line = found
        if kind == "skill":
            content["skills"].append(fact["id"])
        else:
            _add_line(content, fact, line, {"required": [], "nice": []})
        text = _content_text(db, content)


def _add_line(content: dict, fact: dict, line: str, kw: dict) -> None:
    section = next((s for s in content["sections"] if s.get("fact_id") == fact["id"]), None)
    if section is None:
        section = _section_for(fact, kw, 0)
        section["bullets"] = []
        idx = next((i for i, s in enumerate(content["sections"]) if s.get("kind") not in ("experience",) and fact["kind"] == "experience"),
                   len(content["sections"]))
        content["sections"].insert(idx, section)
    section["bullets"].append({"text": line, "fact_ids": [fact["id"]]})


def _word_count(db: Database, content: dict) -> int:
    return len(_content_text(db, content).split())


def _bullet_key(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def _insert_section(content: dict, section: dict) -> None:
    rank = SECTION_RANK.get(section["kind"], 3)
    idx = 0
    for i, s in enumerate(content["sections"]):
        if SECTION_RANK.get(s.get("kind"), 3) <= rank:
            idx = i + 1
    content["sections"].insert(idx, section)


def _long_summary(db: Database, job: dict | None, content: dict, facts: list[dict], kw: dict) -> dict | None:
    """A fuller summary built only from verified facts: target title, recent roles and the strongest skills."""
    by_id = {f["id"]: f for f in facts}
    skills = _skill_order([by_id[i] for i in content.get("skills", []) if i in by_id], kw)[:8]
    roles = []
    for s in content.get("sections", []):
        if s.get("kind") == "experience" and s.get("fact_id") in by_id and s.get("title") and s.get("org"):
            roles.append((s["title"], s["org"], s["fact_id"]))
    parts, ids = [], []
    title = ats.clean_title((job or {}).get("title", ""))
    if title:
        parts.append(f"Targeting {title} roles.")
    if roles:
        parts.append("Experience as " + "; ".join(f"{t} at {o}" for t, o, _ in roles[:3]) + ".")
        ids += [fid for _, _, fid in roles[:3]]
    if skills:
        parts.append("Core skills: " + ", ".join(display(f["subject"]) for f in skills) + ".")
        ids += [f["id"] for f in skills]
    if not parts or not ids:
        return None
    candidate = {"text": " ".join(parts), "fact_ids": list(dict.fromkeys(ids))}
    return candidate if validate_resume(db, {"summary": candidate})["valid"] else None


def _grounded(db: Database, bullet: dict, projected_facts: list[dict] | None = None) -> bool:
    return validate_resume(db, {"sections": [{"title": "x", "bullets": [bullet]}]}, projected_facts)["valid"]


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def elaborate(db: Database, content: dict, job: dict | None, facts: list[dict], kw: dict, enough,
              projected_facts: list[dict] | None = None) -> list[str]:
    """Last resort when every verified bullet is already used: restate verified facts in complete sentences (role scope,
    tools per role, a skills line, fit with the posting). Every sentence cites the facts it came from and must pass
    the same grounding check as hand-written bullets, so no number or skill is ever introduced."""
    notes: list[str] = []
    by_id = {f["id"]: f for f in facts}
    skill_facts = [f for f in facts if f["kind"] == "skill"]

    def tools_in(fact: dict) -> list[dict]:
        text = f"{fact['subject']} {fact['body']}"
        return [f for f in skill_facts if mentions(text, f["subject"])]

    def push(section: dict, text: str, ids: list[int]) -> bool:
        bullet = {"text": text, "fact_ids": list(dict.fromkeys(ids))}
        if _bullet_key(text) in {_bullet_key(b["text"]) for b in section["bullets"]} or not _grounded(db, bullet, projected_facts):
            return False
        section["bullets"].append(bullet)
        notes.append("Wrote a verified sentence")
        return True

    for sec in content.get("sections", []):
        fact = by_id.get(sec.get("fact_id"))
        if not fact or sec.get("kind") not in ("experience", "project"):
            continue
        used = tools_in(fact)
        if not used:
            continue
        names = [display(f["subject"]) for f in used[:6]]
        if sec["kind"] == "experience" and sec.get("title") and sec.get("org") and sec.get("dates"):
            text = f"Held the {sec['title']} role at {sec['org']} ({sec['dates']}), working hands-on with {_join(names)}."
        elif sec["kind"] == "project":
            text = f"Built {sec['title']} using {_join(names)}."
        else:
            continue
        push(sec, text, [fact["id"]])
        if enough():
            return notes

    comp = next((s_ for s_ in content["sections"] if s_.get("kind") == "list" and s_.get("title") == "Core competencies"), None)
    if comp is None:
        comp = {"kind": "list", "title": "Core competencies", "bullets": []}
    ranked = _skill_order(skill_facts, kw)
    for i in range(0, len(ranked), 4):
        chunk = ranked[i:i + 4]
        push(comp, f"Hands-on with {_join([display(f['subject']) for f in chunk])}.", [f["id"] for f in chunk])
    wanted = [t for t in kw.get("required", []) + kw.get("nice", [])]
    hit = [f for f in ranked if any(canon(f["subject"]) == canon(t) or mentions(f["subject"], t) for t in wanted)]
    title = ats.clean_title((job or {}).get("title", ""))
    if hit and title:
        push(comp, f"Verified skills that match the {title} posting: {_join([display(f['subject']) for f in hit[:8]])}.", [f["id"] for f in hit[:8]])
    if comp["bullets"] and comp not in content["sections"]:
        content["sections"].append(comp)
    if enough():
        return notes

    for sec in content.get("sections", []):
        if sec.get("kind") == "education" and sec.get("fact_id") in by_id and sec.get("title") and sec.get("org"):
            when = f" ({sec['dates']})" if sec.get("dates") else ""
            push(sec, f"Completed {sec['title']} at {sec['org']}{when}.", [sec["fact_id"]])
    if enough():
        return notes

    for sec in content.get("sections", []):
        fact = by_id.get(sec.get("fact_id"))
        if not fact or sec.get("kind") != "experience" or not sec.get("org"):
            continue
        for f in tools_in(fact):
            if push(sec, f"Applied {display(f['subject'])} at {sec['org']} as {sec['title']}.", [fact["id"]]) and enough():
                return notes
    return notes


def expand_content(db: Database, content: dict, job: dict | None, facts: list[dict], kw: dict, target: int = TARGET_WORDS,
                   projected_facts: list[dict] | None = None) -> list[str]:
    """Grow a thin resume toward `target` words using ONLY verified facts: unused bullets, further roles and projects,
    education, remaining skills, then a fuller summary. Stops as soon as the target is met; never invents text."""
    notes: list[str] = []

    def enough() -> bool:
        return _word_count(db, content) >= target

    if enough():
        return notes
    present = {_bullet_key(b["text"]) for s in content.get("sections", []) for b in s.get("bullets", [])}
    used = {s.get("fact_id") for s in content.get("sections", [])}
    by_id = {f["id"]: f for f in facts}

    def spare(fact: dict) -> list[str]:
        out = []
        for line in sorted(_lines(fact["body"]), key=lambda l: -_relevance(l, kw)):
            if line.lower().startswith("technologies:"):
                continue
            keys = {_bullet_key(line), _bullet_key(rewrite_opener(line) or line)}
            if not keys & present:
                out.append(line)
        return out

    def fill(limit: int) -> bool:
        # Round-robin so every entry gains bullets evenly, up to `limit` per entry.
        grew = True
        while grew:
            grew = False
            for section in content.get("sections", []):
                fact = by_id.get(section.get("fact_id"))
                if not fact or section.get("kind") not in ("experience", "project") or len(section["bullets"]) >= limit:
                    continue
                line = next(iter(spare(fact)), None)
                if line:
                    section["bullets"].append({"text": line, "fact_ids": [fact["id"]]})
                    present.add(_bullet_key(line))
                    notes.append("Added a verified bullet")
                    grew = True
                    if enough():
                        return True
        return False

    if fill(4):
        return notes
    for kind in ("experience", "project", "education", "credential"):
        pool = [f for f in facts if f["kind"] == kind and f["id"] not in used]
        pool.sort(key=lambda f: -_relevance(f"{f['subject']} {f['body']}", kw) if kind in ("experience", "project") else -_year(f["end_date"], f["start_date"], f["subject"]))
        for fact in pool:
            section = _section_for(fact, kw, 99)
            if not section["bullets"] and kind in ("education", "credential"):
                section["bullets"] = []
            _insert_section(content, section)
            used.add(fact["id"])
            present.update(_bullet_key(b["text"]) for b in section["bullets"])
            notes.append(f"Added {section['title'] or 'a section'} from your verified facts")
            if enough():
                return notes
    have = set(content.get("skills", []))
    for f in _skill_order([f for f in facts if f["kind"] == "skill" and f["id"] not in have], kw):
        if len(content.get("skills", [])) >= MAX_SKILLS_EXPANDED:
            break
        content.setdefault("skills", []).append(f["id"])
        notes.append("Added a verified skill")
        if enough():
            return notes
    if fill(8):
        return notes
    notes += elaborate(db, content, job, facts, kw, enough, projected_facts)
    if enough():
        return notes
    summary = _long_summary(db, job, content, facts, kw)
    if summary and summary["text"] != (content.get("summary") or {}).get("text") and len(summary["text"]) > len((content.get("summary") or {}).get("text", "")):
        content["summary"] = summary
        notes.append("Wrote a fuller summary from your verified facts")
    return notes


# ---------- suggestions ----------
def _sid(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def rewrite_opener(text: str) -> str | None:
    stripped = text.strip()
    lowered = stripped.lower()
    for weak in sorted(ats.WEAK_OPENERS, key=len, reverse=True):
        if lowered.startswith(weak + " "):
            rest = stripped[len(weak):].strip()
            for ger in sorted(ats.GERUNDS, key=len, reverse=True):
                if rest.lower().startswith(ger + " "):
                    return f"{ats.GERUNDS[ger]} {rest[len(ger):].strip()}"
            return f"{ats.WEAK_OPENERS[weak]} {rest}" if rest else None
    return None


def strip_pronoun(text: str) -> str | None:
    m = re.match(r"^(?:I|We)\s+([a-z].*)$", text.strip())
    if not m:
        return None
    rest = m.group(1)
    rest = rest[0].upper() + rest[1:]
    return rewrite_opener(rest) or rewrite_opener(re.sub(r"^(?:Was|Were|Am|Have been|Had been)\s+", "", rest, flags=re.I)) or rest


def _bullet_order_ok(section: dict, kw: dict) -> bool:
    scores = [_relevance(b["text"], kw) for b in section.get("bullets", [])]
    return scores == sorted(scores, reverse=True)


def build_suggestions(db: Database, job: dict | None, content: dict, report: dict, tid: str, session: dict | None = None,
                      estimate: bool = True, projected_facts: list[dict] | None = None) -> list[dict]:
    facts = _verified(db) + (projected_facts or [])
    by_id = {f["id"]: f for f in facts}
    kw = report.get("keywords") or ats.job_keywords(db, job)
    out: list[dict] = []

    def add(kind: str, sid: str, title: str, detail: str, patch: dict | None, applicable: bool = True,
            needs_confirmation: bool = False, term: str = "") -> None:
        out.append({"id": sid, "kind": kind, "title": title, "detail": detail, "patch": patch, "applicable": applicable,
                    "needs_confirmation": needs_confirmation, "term": term, "impact": None, "projected_after": None,
                    "impact_basis": "full_score", "group": "confirm" if kind == "gap" else "polish" if patch else "manual",
                    "locked": False})

    skills = [by_id[i] for i in content.get("skills", []) if i in by_id]
    desired = [f["id"] for f in _skill_order(skills, kw)]
    if desired != content.get("skills", []):
        add("order", _sid("skills", desired), "Lead the skills line with posting keywords",
            "Recruiters skim the first few skills; matching ones should come first.", {"op": "set_skills", "skills": desired})

    for m in report.get("missing", []):
        term = m["term"]
        found = _evidence_for(term, facts, content)
        if found and found[0] == "skill":
            add("keyword", _sid("skill", found[1]["id"]), f"Add {display(found[1]['subject'])} to skills",
                f"The posting asks for {m['display']}{' (required)' if m['required'] else ''} and it is a verified skill in your profile.",
                {"op": "add_skill", "fact_id": found[1]["id"]}, term=term)
        elif found:
            f, line = found[1], found[2]
            add("keyword", _sid("line", f["id"], line), f"Show your {m['display']} experience",
                f"Adds this verified line from “{rr.split_header(f['subject'])[0]}”: {line}",
                {"op": "add_bullet", "fact_id": f["id"], "text": line}, term=term)
        else:
            pending = db.one("SELECT id FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='proposed' AND lower(subject)=?", (term.lower(),))
            add("gap", _sid("gap", term), f"{m['display']} is not in your verified facts",
                ("You proposed this skill already. If it is true, confirm it in Fix everything with the required attestation; otherwise verify it in Profile & facts."
                 if pending else "We won't add skills you haven't confirmed. If you really have it, confirm it in Fix everything with the required attestation."),
                None, applicable=False, needs_confirmation=True, term=term)

    title_comp = next((c["score"] for c in report.get("components", []) if c["id"] == "title_match"), None)
    if job and title_comp is not None and title_comp < 100:
        matched = [f for f in _skill_order(skills, kw) if any(mentions(f["subject"], t) or canon(f["subject"]) == canon(t)
                                                              for t in kw["required"] + kw["nice"])] or skills
        summary = compose_summary(db, job, matched)
        if summary and summary["text"] != (content.get("summary") or {}).get("text"):
            add("title", _sid("summary", summary["text"]), "Mirror the job title in your summary",
                f"New summary: {summary['text']}", {"op": "set_summary", **summary})

    seen: set[str] = set()
    for si, section in enumerate(content.get("sections", [])):
        for b in section.get("bullets", []):
            text = b["text"]
            key = re.sub(r"\W+", " ", text.lower()).strip()
            if key in seen:
                continue
            seen.add(key)
            new = rewrite_opener(text)
            if new and validate_resume(db, {"sections": [{"bullets": [{"text": new, "fact_ids": b["fact_ids"]}]}]})["valid"]:
                add("verb", _sid("verb", text), "Start with a strong action verb", f"“{text}” → “{new}”",
                    {"op": "replace_text", "old": text, "new": new})
                continue
            new = strip_pronoun(text)
            if new and validate_resume(db, {"sections": [{"bullets": [{"text": new, "fact_ids": b["fact_ids"]}]}]})["valid"]:
                add("pronoun", _sid("pronoun", text), "Remove first-person pronoun", f"“{text}” → “{new}”",
                    {"op": "replace_text", "old": text, "new": new})
    if any(not _bullet_order_ok(s, kw) for s in content.get("sections", []) if s.get("kind") in ("experience", "project")):
        add("order", _sid("bullets", json.dumps([[b["text"] for b in s.get("bullets", [])] for s in content["sections"]])),
            "Put the most relevant bullet first in each role", "Bullets that mention posting keywords move to the top.",
            {"op": "reorder_bullets", "kw": {"required": kw["required"], "nice": kw["nice"]}})

    words = (report.get("stats") or {}).get("words") or 0
    tiers = [t for t in WORD_TIERS if words < t]
    reachable = 0
    for tier in tiers:
        expand_patch = {"op": "expand_content", "target": tier + 25 if tier == ats.MIN_WORDS else tier,
                        "job_title": (job or {}).get("title", ""), "kw": {"required": kw["required"], "nice": kw["nice"]}}
        try:
            grown, _ = apply_patch(db, content, expand_patch, tid)
        except StudioError:
            continue
        got = _word_count(db, grown)
        if got > words and (got >= tier or not reachable):
            reachable = max(reachable, got)
            note = "" if got >= tier else f" (your verified facts reach about {got})"
            add("expand", _sid("expand", tier, words), f"Grow to {tier}+ words with verified detail{note}",
                f"This resume has {words} words. Uses every verified fact with 3-4 bullets per entry first, then more roles, projects and skills. Never invents text.",
                expand_patch)
    if words < ats.MIN_WORDS:
        if not reachable:
            add("manual", _sid("words", words), f"{words} words · aim for {ats.MIN_WORDS}+",
                "All your verified facts are already used. Add more detail (bullets, projects, skills) in Profile & facts and verify it, then rebuild.",
                None, applicable=False)

    dup_check = next((c for c in report.get("checks", []) if c["id"] == "duplicates"), None)
    if dup_check and dup_check["level"] != "ok":
        add("clean", _sid("dups", dup_check["label"]), "Remove duplicate bullets", dup_check["label"], {"op": "remove_duplicates"})

    in_contacts = set(content.get("contact_ids", []))
    for fid in _contact_ids(facts):
        if fid not in in_contacts:
            add("contact", _sid("contact", fid), f"Add {rr.contact_value(by_id[fid]['subject'])[0].title()} to the header",
                f"Verified contact: {rr.contact_value(by_id[fid]['subject'])[1]}", {"op": "add_contact", "fact_id": fid})

    used = {s.get("fact_id") for s in content.get("sections", [])}
    for f in facts:
        if f["kind"] in ("education", "credential") and f["id"] not in used:
            add("section", _sid("edu", f["id"]), f"Add {rr.split_header(f['subject'])[0]}",
                "Verified education or credential missing from this resume.", {"op": "add_section", "fact_id": f["id"]})

    pages = (report.get("stats") or {}).get("pages") or 1
    if pages > 1:
        if any(len(s.get("bullets", [])) > 3 for s in content.get("sections", [])):
            add("fit", _sid("cap", pages, len(content.get("sections", []))), "Trim to the strongest 3 bullets per entry",
                "Keeps the most relevant bullets so the resume moves toward one page.", {"op": "cap_bullets", "n": 3})
        if tid != "compact":
            add("fit", _sid("tpl", "compact"), "Switch to the Compact template",
                "Tighter type and margins usually fit one more page of content.", {"op": "set_template", "template": "compact"})

    for c in report.get("checks", []):
        if c["id"] in ("cliches", "length") and c["level"] != "ok":
            add("manual", _sid("manual", c["id"], c["label"]), c["label"], "Reword these in the editor; meaning changes need your judgement.",
                None, applicable=False)

    if estimate:
        _estimate(db, job, content, tid, out)
    order = {"keyword": 0, "title": 1, "expand": 2, "order": 2, "verb": 3, "contact": 4, "section": 5, "fit": 6, "pronoun": 7,
             "clean": 8, "gap": 9, "manual": 10}
    group_order = {"improve": 0, "confirm": 1, "polish": 2, "manual": 3}
    out.sort(key=lambda s: (group_order.get(s["group"], 4), -(s["impact"] or 0), order.get(s["kind"], 11)))
    if session is not None:
        limit = PLANS[plan_name(db, session)]["suggestions"]
        if limit is not None:
            shown = 0
            for s in out:
                if s["kind"] == "gap":
                    continue
                if shown < limit:
                    shown += 1
                else:
                    s.update({"locked": True, "patch": None, "detail": "Upgrade to Pro to see and apply this suggestion."})
    return out


def _projected_layout(db: Database, content: dict, terms: list[str]) -> dict:
    layout = rr.build_layout(db, content)
    skills = list(layout.get("skills", []))
    for term in terms:
        if term and not any(mentions(skill, term) or mentions(term, skill) for skill in skills):
            skills.append(display(term))
    layout["skills"] = skills
    return layout


def _estimate_gaps(db: Database, job: dict | None, content: dict, tid: str, base_score: float | None,
                   gaps: list[dict]) -> None:
    for gap in gaps:
        projected = ats.score(db, job, content, tid,
                              layout_override=_projected_layout(db, content, [gap["term"]]))["score"]
        gap.update({"impact": round(projected - base_score, 1) if projected is not None and base_score is not None else None,
                    "projected_after": projected, "impact_basis": "attested_projection"})


def _estimate(db: Database, job: dict | None, content: dict, tid: str, suggestions: list[dict]) -> None:
    baseline = ats.score(db, job, content, tid)
    base = baseline["score"]
    for s in suggestions:
        if s["kind"] == "gap":
            _estimate_gaps(db, job, content, tid, base, [s])
            s["group"] = "confirm"
            continue
        patch = s.get("patch")
        if not s["applicable"] or not patch:
            s["group"] = "manual"
            continue
        try:
            patched, patched_tid = apply_patch(db, content, patch, tid)
            new = ats.score(db, job, patched, patched_tid)["score"]
            s["impact"] = round(new - base, 1) if new is not None and base is not None else None
            s["projected_after"] = new
            s["impact_basis"] = "full_score"
            s["group"] = "improve" if s["impact"] is not None and s["impact"] > 0 else "polish"
        except StudioError:
            s["applicable"] = False
            s["group"] = "manual"


def apply_patch(db: Database, content: dict, patch: dict, tid: str,
                projected_facts: list[dict] | None = None) -> tuple[dict, str]:
    c = copy.deepcopy(content)
    op = patch.get("op")
    facts = {f["id"]: f for f in _verified(db)}
    facts.update({f["id"]: f for f in (projected_facts or [])})
    if op == "set_skills":
        c["skills"] = [i for i in patch["skills"] if i in facts]
    elif op == "add_skill":
        if patch["fact_id"] not in facts:
            raise StudioError(409, "that fact is no longer verified")
        c.setdefault("skills", []).append(patch["fact_id"])
    elif op == "add_bullet":
        f = facts.get(patch["fact_id"])
        if not f or patch["text"] not in _lines(f["body"]):
            raise StudioError(409, "that fact changed; refresh suggestions")
        _add_line(c, f, patch["text"], {"required": [], "nice": []})
    elif op == "replace_text":
        hit = False
        for s in c.get("sections", []):
            for b in s.get("bullets", []):
                if b["text"] == patch["old"]:
                    b["text"], hit = patch["new"], True
        if not hit:
            raise StudioError(409, "that bullet changed; refresh suggestions")
    elif op == "set_summary":
        c["summary"] = {"text": patch["text"], "fact_ids": patch["fact_ids"]}
    elif op == "remove_duplicates":
        seen: set[str] = set()
        for s in c.get("sections", []):
            keep = []
            for b in s.get("bullets", []):
                key = re.sub(r"\W+", " ", b["text"].lower()).strip()
                if key not in seen:
                    seen.add(key)
                    keep.append(b)
            s["bullets"] = keep
    elif op == "add_contact":
        if patch["fact_id"] not in facts:
            raise StudioError(409, "that contact is no longer verified")
        ids = c.get("contact_ids", []) + [patch["fact_id"]]
        c["contact_ids"] = [i for i in _contact_ids(list(facts.values())) if i in ids]
    elif op == "add_section":
        f = facts.get(patch["fact_id"])
        if not f:
            raise StudioError(409, "that fact is no longer verified")
        c.setdefault("sections", []).append(_section_for(f, {"required": [], "nice": []}, 2))
    elif op == "expand_content":
        stub = {"title": patch.get("job_title", ""), "id": None}
        expand_content(db, c, stub if stub["title"] else None, list(facts.values()), patch.get("kw") or {"required": [], "nice": []},
                       int(patch.get("target") or TARGET_WORDS), projected_facts=projected_facts)
    elif op == "reorder_bullets":
        job_kw = patch.get("kw") or {"required": [], "nice": []}
        for s in c.get("sections", []):
            s["bullets"] = sorted(s.get("bullets", []), key=lambda b: -_relevance(b["text"], job_kw))
    elif op == "cap_bullets":
        for s in c.get("sections", []):
            s["bullets"] = s.get("bullets", [])[:int(patch.get("n", 3))]
    elif op == "set_template":
        return c, patch["template"]
    else:
        raise StudioError(400, f"unknown change '{op}'")
    return c, tid


# ---------- builds and versions ----------
def _job(db: Database, job_id: int | None) -> dict | None:
    return db.one("SELECT * FROM jobs WHERE id=?", (job_id,)) if job_id else None


def _build_row(db: Database, build_id: int) -> dict:
    row = db.one("SELECT * FROM studio_builds WHERE id=? AND owner_id=current_owner()", (build_id,))
    if not row:
        raise StudioError(404, "resume build not found")
    return row


def _content(db: Database, resume_id: int) -> dict:
    row = db.one("SELECT content FROM resume_versions WHERE id=? AND owner_id=current_owner()", (resume_id,))
    if not row:
        raise StudioError(404, "resume not found")
    return json.loads(row["content"])


def _title(job: dict | None) -> str:
    return f"{job['title'][:80]} @ {job['company'][:60]}" if job else "General resume"


def _save(db: Database, job: dict | None, content: dict, actor: str) -> int:
    saved = save_resume(db, _title(job), content, job["id"] if job else None, actor)
    if not saved["valid"]:
        raise StudioError(422, "Not saved: " + "; ".join(p["message"] for p in saved["problems"][:5]))
    return saved["id"]


def new_build(db: Database, job: dict | None, content: dict, tid: str, actor: str, note: str) -> int:
    rid = _save(db, job, content, actor)
    report = ats.score(db, job, content, tid)
    now = now_iso()
    with db.tx() as conn:
        bid = conn.execute("INSERT INTO studio_builds (job_id, resume_id, template, title, company, score, report, version, created_by, "
                           "created_at, updated_at) VALUES (?,?,?,?,?,?,?,1,?,?,?)",
                           (job["id"] if job else None, rid, tid, job["title"] if job else "General resume",
                            job["company"] if job else "", report["score"], json.dumps(report), actor, now, now)).lastrowid
        conn.execute("INSERT INTO studio_versions (build_id, version, resume_id, template, score, note, created_by, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (bid, 1, rid, tid, report["score"], note, actor, now))
        db.audit(actor, "studio.build", "studio_build", bid, json.dumps({"job_id": job["id"] if job else None, "score": report["score"]}), conn)
    return bid


def save_version(db: Database, build: dict, content: dict, tid: str, note: str, actor: str) -> dict:
    job = _job(db, build["job_id"])
    rid = _save(db, job, content, actor)
    report = ats.score(db, job, content, tid)
    version = build["version"] + 1
    now = now_iso()
    with db.tx() as conn:
        conn.execute("UPDATE studio_builds SET resume_id=?, template=?, score=?, report=?, version=?, updated_at=? "
                     "WHERE owner_id=current_owner() AND id=?",
                     (rid, tid, report["score"], json.dumps(report), version, now, build["id"]))
        conn.execute("INSERT INTO studio_versions (build_id, version, resume_id, template, score, note, created_by, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (build["id"], version, rid, tid, report["score"], note[:300], actor, now))
        db.audit(actor, "studio.version", "studio_build", build["id"], json.dumps({"version": version, "note": note[:120]}), conn)
    return report


def polish(db: Database, content: dict) -> tuple[dict, dict]:
    """Optional AI rewrite of bullets; a rewrite is kept only if it validates and keeps every skill term."""
    from . import ai
    from .llm import LLMError, complete
    from .matching import SKILL_VOCAB
    if not ai.ai_enabled(db):
        raise StudioError(400, "AI polish needs an AI provider. Add one in AI & APIs, or build without polish.")
    c = copy.deepcopy(content)
    changed = kept = 0
    model = ""
    budget = 20
    for s in c.get("sections", []):
        for b in s.get("bullets", []):
            if budget <= 0:
                break
            budget -= 1
            try:
                out = complete(db, ai._vault, POLISH_SYSTEM, b["text"], purpose="resume_polish")
            except LLMError:
                kept += 1
                continue
            model = out.get("model", model)
            text = out["text"].strip().strip('"').strip()
            terms = [t for t in SKILL_VOCAB if mentions(b["text"], t)]
            candidate = {"text": text[:400], "fact_ids": b["fact_ids"]}
            ok = (text and "\n" not in text and len(text) <= len(b["text"]) * 1.4 + 30
                  and all(mentions(text, t) for t in terms)
                  and validate_resume(db, {"sections": [{"bullets": [candidate]}]})["valid"])
            if ok:
                b["text"] = candidate["text"]
            changed, kept = changed + bool(ok), kept + (not ok)
    return c, {"changed": changed, "kept_original": kept, "model": model}


def build(db: Database, session: dict, job_id: int | None, tid: str, ai_polish: bool) -> dict:
    check_template(db, session, tid)
    if ai_polish:
        require(db, session, "ai_polish")
        from . import ai
        if not ai.ai_enabled(db):
            raise StudioError(400, "AI polish needs an AI provider. Add one in AI & APIs, or build without polish.")
    if not db.one("SELECT 1 x FROM candidate_facts WHERE owner_id=current_owner() AND status='verified'"):
        raise StudioError(400, "Verify some facts first (Profile & facts) — the studio only uses verified facts.")
    job = _job(db, job_id)
    if job_id and not job:
        raise StudioError(404, "job not found")
    consume(db, session, "builds")
    content = compose(db, job)
    note, polish_info = "Auto-built from verified facts", None
    if ai_polish:
        content, polish_info = polish(db, content)
        note += f"; AI polish kept {polish_info['changed']} rewrite(s)"
    bid = new_build(db, job, content, tid, session["username"], note)
    return {**detail(db, bid, session), "polish": polish_info}


def bulk(db: Database, session: dict, tid: str, count: int) -> dict:
    plan = PLANS[plan_name(db, session)]
    if not plan["bulk"]:
        require(db, session, "bulk")
    check_template(db, session, tid)
    count = max(1, min(int(count), plan["bulk"]))
    jobs = db.query("SELECT j.* FROM jobs j     JOIN job_scores s ON s.job_id=j.id AND s.owner_id=current_owner() WHERE j.status='open' AND "
                        "j.id NOT IN (SELECT job_id FROM studio_builds WHERE owner_id=current_owner() AND job_id IS NOT NULL) ORDER BY s.score DESC LIMIT ?", (count,))
    built, stopped = [], ""
    for job in jobs:
        try:
            consume(db, session, "builds")
        except StudioError as exc:
            stopped = exc.message
            break
        bid = new_build(db, job, compose(db, job), tid, session["username"], "Bulk auto-build")
        row = _build_row(db, bid)
        built.append({"id": bid, "title": row["title"], "company": row["company"], "score": row["score"]})
    return {"built": built, "stopped": stopped}


def _versions(db: Database, build_id: int) -> list[dict]:
    return db.query("SELECT v.version, v.resume_id, v.template, v.score, v.note, v.created_by, v.created_at FROM studio_versions v "
                    "JOIN studio_builds b ON b.id=v.build_id AND b.owner_id=current_owner() "
                    "WHERE v.build_id=? ORDER BY v.version", (build_id,))


def _version(db: Database, build_id: int, version: int) -> dict | None:
    return db.one("SELECT v.* FROM studio_versions v JOIN studio_builds b ON b.id=v.build_id AND b.owner_id=current_owner() "
                  "WHERE v.build_id=? AND v.version=?", (build_id, version))


def person_name(db: Database, layout: dict, session: dict) -> str:
    from . import tenancy
    return layout.get("name") or str(tenancy.get_setting(db, "profile.name", "") or "") or session["username"]


def detail(db: Database, build_id: int, session: dict) -> dict:
    b = _build_row(db, build_id)
    job = _job(db, b["job_id"])
    content = _content(db, b["resume_id"])
    report = json.loads(b["report"] or "{}")
    layout = rr.build_layout(db, content)
    return {
        "id": b["id"], "job_id": b["job_id"], "title": b["title"], "company": b["company"], "template": b["template"],
        "version": b["version"], "score": b["score"], "band": ats.band(b["score"]), "created_at": b["created_at"],
        "updated_at": b["updated_at"], "content": content, "layout": layout, "report": report,
        "suggestions": build_suggestions(db, job, content, report, b["template"], session),
        "versions": _versions(db, build_id), "filename": rr.safe_filename(person_name(db, layout, session), b["company"]),
        "job": {"id": job["id"], "title": job["title"], "company": job["company"], "url": job["url"], "location": job["location"]} if job else None,
        "plan": plan_info(db, session),
    }


def list_builds(db: Database, q: str = "") -> list[dict]:
    like = f"%{q.strip()}%"
    rows = db.query("SELECT id, job_id, title, company, template, score, version, created_at, updated_at FROM studio_builds "
                    "WHERE owner_id=current_owner() AND (title LIKE ? OR company LIKE ?) ORDER BY updated_at DESC LIMIT 300", (like, like))
    for r in rows:
        r["band"] = ats.band(r["score"])
        r["history"] = [v["score"] for v in db.query("SELECT score FROM studio_versions WHERE build_id=? ORDER BY version", (r["id"],))]
    return rows


def apply(db: Database, session: dict, build_id: int, ids: list[str]) -> dict:
    ids = [str(i) for i in ids][:50]
    if not ids:
        raise StudioError(400, "choose at least one suggestion")
    if len(ids) > 1:
        require(db, session, "apply_all")
    b = _build_row(db, build_id)
    job = _job(db, b["job_id"])
    content = _content(db, b["resume_id"])
    report = json.loads(b["report"] or "{}")
    suggestions = {s["id"]: s for s in build_suggestions(db, job, content, report, b["template"], session)}
    chosen = [suggestions[i] for i in ids if i in suggestions and suggestions[i]["applicable"] and not suggestions[i]["locked"]]
    if not chosen:
        raise StudioError(409, "Those suggestions no longer apply. Refresh to see the current list.")
    consume(db, session, "edits", 1)
    before_text = rr.render_text(rr.build_layout(db, content), b["template"])
    tid = b["template"]
    for s in chosen:
        patch = s["patch"]
        if patch["op"] == "set_template":
            check_template(db, session, patch["template"])
        content, tid = apply_patch(db, content, patch, tid)
    new_report = save_version(db, b, content, tid, "Applied: " + "; ".join(s["title"] for s in chosen), session["username"])
    after_text = rr.render_text(rr.build_layout(db, content), tid)
    return {"before": b["score"], "after": new_report["score"], "applied": [s["title"] for s in chosen],
            "diff": text_diff(before_text, after_text), "build": detail(db, build_id, session)}


# ---------- one-click optimise ----------
TARGET = 95.0
MAX_ROUNDS = 6


def _gaps(report: dict) -> list[dict]:
    return [{"term": m["term"], "display": m["display"], "required": bool(m["required"]),
             "applicable": False, "needs_confirmation": True} for m in report.get("missing", [])]


def _projected_with_gaps(db: Database, session: dict, job: dict | None, content: dict, tid: str, report: dict) -> float | None:
    """Full-score projection after in-memory gap confirmation and any newly worthwhile safe fixes."""
    terms = [m["term"] for m in report.get("missing", [])]
    if not terms:
        return report.get("score")
    projected = ats.score(db, job, content, tid, layout_override=_projected_layout(db, content, terms))
    projected["missing"] = report.get("missing", [])
    result = _optimise(db, session, job, content, tid, projected, projection_terms=terms)
    return result["report"].get("score")


def _optimise(db: Database, session: dict, job: dict | None, content: dict, tid: str, report: dict,
              projection_terms: list[str] | None = None) -> dict:
    """Apply every safe suggestion, re-score, and repeat until nothing improves. Never returns a lower score."""
    projection_terms = projection_terms or []
    projected_facts = [{"id": -(index + 1), "kind": "skill", "subject": display(term), "body": "", "level": "listed", "status": "verified", "start_date": None, "end_date": None}
                       for index, term in enumerate(projection_terms)]
    base_skills = rr.build_layout(db, content).get("skills", [])
    projected_words = sum(len(display(term).split()) for term in projection_terms
                          if not any(mentions(skill, term) or mentions(term, skill) for skill in base_skills))

    def current_report(current_content: dict, current_tid: str) -> dict:
        if projection_terms:
            return ats.score(db, job, current_content, current_tid,
                             layout_override=_projected_layout(db, current_content, projection_terms))
        return ats.score(db, job, current_content, current_tid)

    if projection_terms:
        missing = report.get("missing", [])
        report = current_report(content, tid)
        report["missing"] = missing
    best = {"content": content, "tid": tid, "report": report, "applied": []}
    current, cur_tid, cur_report, applied, rounds = content, tid, report, [], 0
    for rounds in range(1, MAX_ROUNDS + 1):
        changed = False
        suggestions = build_suggestions(db, job, current, cur_report, cur_tid, None, estimate=False,
                                         projected_facts=projected_facts)
        for s in suggestions:
            patch = s["patch"]
            if not s["applicable"] or not patch:
                continue
            if patch["op"] == "set_template" and not template_allowed(db, session, patch["template"]):
                continue
            if patch["op"] == "expand_content" and patch.get("target", 0) > TARGET_WORDS:
                continue  # longer tiers are the user's choice, not part of one-click optimise
            if projection_terms and patch["op"] == "expand_content" and projected_words:
                patch = {**patch, "target": max(1, int(patch.get("target") or TARGET_WORDS) - projected_words)}
            try:
                nxt, nxt_tid = apply_patch(db, current, patch, cur_tid, projected_facts=projected_facts)
            except StudioError:
                continue
            if nxt != current or nxt_tid != cur_tid:
                current, cur_tid, changed = nxt, nxt_tid, True
                applied.append(s["title"])
        if not changed:
            break
        cur_report = current_report(current, cur_tid)
        if (cur_report["score"] or 0) >= (best["report"].get("score") or 0):
            best = {"content": current, "tid": cur_tid, "report": cur_report, "applied": list(applied)}
    return {**best, "rounds": rounds}


def confirm_skills(db: Database, session: dict, terms: list[str], job_id: int | None) -> list[dict]:
    """Record skills the signed-in user explicitly confirmed they have, as verified facts attributed to that user."""
    out, now, actor = [], now_iso(), session["username"]
    for raw in terms[:20]:
        subject = re.sub(r"\s+", " ", str(raw or "")).strip()[:80]
        if len(subject) < 2:
            continue
        existing = db.one("SELECT id, status FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND lower(subject)=?", (subject.lower(),))
        quote = (f"Confirmed by {actor} in Resume Studio: \"I have this skill\""
                 + (f" (gap in job #{job_id})" if job_id else "") + ".")
        with db.tx() as conn:
            if existing:
                fid = existing["id"]
                conn.execute("UPDATE candidate_facts SET status='verified', verified_by=?, verified_at=? WHERE id=? AND owner_id=current_owner()", (actor, now, fid))
            else:
                fid = conn.execute("INSERT INTO candidate_facts (kind, subject, body, level, status, verified_by, verified_at, created_at) "
                                   "VALUES ('skill',?,'','listed','verified',?,?,?)", (subject, actor, now, now)).lastrowid
            conn.execute("INSERT INTO fact_evidence (fact_id, source, quote, created_at) VALUES (?,?,?,?)",
                         (fid, "resume-studio-confirmation", quote, now))
            db.audit(actor, "fact.confirm", "fact", fid, json.dumps({"subject": subject, "source": "resume-studio"}), conn)
        out.append({"id": fid, "subject": subject, "was": existing["status"] if existing else None})
    return out


def optimise_preview(db: Database, session: dict, build_id: int) -> dict:
    b = _build_row(db, build_id)
    job = _job(db, b["job_id"])
    content = _content(db, b["resume_id"])
    report = json.loads(b["report"] or "{}")
    plan = PLANS[plan_name(db, session)]
    result = _optimise(db, session, job, content, b["template"], report)
    projected = result["report"].get("score") or 0
    gaps = _gaps(result["report"])
    _estimate_gaps(db, job, result["content"], result["tid"], result["report"].get("score"), gaps)
    pending = {r["s"] for r in db.query("SELECT lower(subject) s FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status IN ('proposed','rejected')")}
    for g in gaps:
        g["proposed"] = g["term"].lower() in pending or g["display"].lower() in pending
    return {"before": b["score"], "projected": projected, "verified_ceiling": projected,
            "ceiling_basis": "safe_fixes_with_current_verified_facts", "target": TARGET, "target_met": projected >= TARGET,
            "with_gaps": _projected_with_gaps(db, session, job, result["content"], result["tid"], result["report"]),
            "changes": result["applied"], "gaps": gaps, "allowed": bool(plan["apply_all"]),
            "manual": [c["label"] for c in result["report"].get("checks", []) if c["id"] in ("cliches", "length", "words") and c["level"] != "ok"]}


def optimise(db: Database, session: dict, build_id: int, confirm: list[str] | None = None) -> dict:
    require(db, session, "apply_all")
    b = _build_row(db, build_id)
    job = _job(db, b["job_id"])
    confirmed = confirm_skills(db, session, confirm or [], b["job_id"]) if confirm else []
    content = _content(db, b["resume_id"])
    report = ats.score(db, job, content, b["template"]) if confirmed else json.loads(b["report"] or "{}")
    result = _optimise(db, session, job, content, b["template"], report)
    if result["content"] == content and result["tid"] == b["template"]:
        if not confirmed:
            raise StudioError(409, "Nothing left to apply automatically. Confirm missing skills you really have, or edit wording by hand.")
    consume(db, session, "edits", 1)
    before_text = rr.render_text(rr.build_layout(db, content), b["template"])
    note = "Optimised: " + "; ".join(dict.fromkeys(result["applied"]))
    if confirmed:
        note = f"Confirmed {', '.join(c['subject'] for c in confirmed)}. " + note
    new_report = save_version(db, b, result["content"], result["tid"], note, session["username"])
    after_text = rr.render_text(rr.build_layout(db, result["content"]), result["tid"])
    after = new_report["score"] or 0
    return {"before": b["score"], "after": after, "target": TARGET, "target_met": after >= TARGET,
            "applied": list(dict.fromkeys(result["applied"])), "rounds": result["rounds"], "confirmed": confirmed,
            "gaps": _gaps(new_report), "diff": text_diff(before_text, after_text), "build": detail(db, build_id, session)}


def text_diff(a: str, b: str) -> list[dict]:
    out = []
    for line in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        out.append({"op": line[0], "text": line[1:]})
    return out[:200]


def edit(db: Database, session: dict, build_id: int, body: dict) -> dict:
    b = _build_row(db, build_id)
    cur = _content(db, b["resume_id"])
    new = copy.deepcopy(cur)
    facts = {f["id"]: f for f in _verified(db)}
    if "summary" in body:
        text = str(body.get("summary") or "").strip()[:600]
        if not text:
            new.pop("summary", None)
        else:
            ids = list((cur.get("summary") or {}).get("fact_ids", []))
            ids += [f["id"] for f in facts.values() if f["kind"] == "skill" and mentions(text, f["subject"]) and f["id"] not in ids]
            new["summary"] = {"text": text, "fact_ids": ids}
    if "sections" in body:
        sections = []
        for s in body.get("sections") or []:
            try:
                base = cur["sections"][int(s["src"])]
            except (KeyError, IndexError, TypeError, ValueError):
                raise StudioError(400, "unknown section in edit")
            out = {k: v for k, v in base.items() if k != "bullets"}
            out["bullets"] = []
            for item in s.get("bullets") or []:
                text = str(item.get("text") or "").strip()[:400]
                if not text:
                    continue
                if item.get("src") is not None:
                    try:
                        ids = base["bullets"][int(item["src"])]["fact_ids"]
                    except (IndexError, TypeError, ValueError):
                        raise StudioError(400, "unknown bullet in edit")
                elif base.get("fact_id"):
                    ids = [base["fact_id"]]
                else:
                    raise StudioError(400, "New bullets can only be added to an entry that is backed by a fact.")
                out["bullets"].append({"text": text, "fact_ids": ids})
            sections.append(out)
        new["sections"] = sections
    if "skills" in body:
        new["skills"] = [int(i) for i in body.get("skills") or []][:60]
    if "contact_ids" in body:
        new["contact_ids"] = [int(i) for i in body.get("contact_ids") or []][:10]
    check = validate_resume(db, new)
    if not check["valid"]:
        raise StudioError(422, "Not saved — every claim must be backed by verified facts: "
                          + "; ".join(p["message"] for p in check["problems"][:5]))
    consume(db, session, "edits")
    tid = str(body.get("template") or b["template"])
    check_template(db, session, tid)
    report = save_version(db, b, new, tid, str(body.get("note") or "Manual edit")[:120], session["username"])
    return {"before": b["score"], "after": report["score"], "build": detail(db, build_id, session)}


def revert(db: Database, session: dict, build_id: int, version: int) -> dict:
    b = _build_row(db, build_id)
    v = _version(db, build_id, version)
    if not v:
        raise StudioError(404, "version not found")
    consume(db, session, "edits")
    tid = v["template"] if template_allowed(db, session, v["template"]) else b["template"]
    save_version(db, b, _content(db, v["resume_id"]), tid, f"Reverted to v{version}", session["username"])
    return detail(db, build_id, session)


def duplicate(db: Database, session: dict, build_id: int, job_id: int | None) -> dict:
    b = _build_row(db, build_id)
    job = _job(db, job_id) if job_id else _job(db, b["job_id"])
    if job_id and not job:
        raise StudioError(404, "job not found")
    consume(db, session, "builds")
    bid = new_build(db, job, _content(db, b["resume_id"]), b["template"], session["username"], f"Duplicated from build #{build_id}")
    return detail(db, bid, session)


def delete(db: Database, build_id: int, actor: str) -> None:
    _build_row(db, build_id)
    with db.tx() as conn:
        conn.execute("DELETE FROM studio_builds WHERE id=? AND owner_id=current_owner()", (build_id,))
        db.audit(actor, "studio.delete", "studio_build", build_id, "{}", conn)


def rescore(db: Database, build_id: int, tid: str | None) -> dict:
    b = _build_row(db, build_id)
    tid = tid or b["template"]
    if tid not in rr.TEMPLATES:
        raise StudioError(400, f"unknown template '{tid}'")
    return ats.score(db, _job(db, b["job_id"]), _content(db, b["resume_id"]), tid)


def compare(db: Database, session: dict, build_id: int, a: int, b_: int) -> dict:
    require(db, session, "compare")
    b = _build_row(db, build_id)
    job = _job(db, b["job_id"])
    out = {}
    texts = []
    for key, ver in (("a", a), ("b", b_)):
        v = _version(db, build_id, ver)
        if not v:
            raise StudioError(404, f"version {ver} not found")
        content = _content(db, v["resume_id"])
        report = ats.score(db, job, content, v["template"], fast=True)
        layout = rr.build_layout(db, content)
        texts.append(rr.render_text(layout, v["template"]))
        out[key] = {"version": ver, "template": v["template"], "score": v["score"], "layout": layout,
                    "components": report["components"], "matched": report["matched"], "note": v["note"]}
    return {**out, "diff": text_diff(*texts)}


def render_file(db: Database, session: dict, build_id: int, fmt: str, tid: str | None) -> tuple[bytes, str, str]:
    b = _build_row(db, build_id)
    tid = check_template(db, session, tid) if tid else b["template"]
    layout = rr.build_layout(db, _content(db, b["resume_id"]))
    base = rr.safe_filename(person_name(db, layout, session), b["company"])
    if fmt == "pdf":
        return rr.render_pdf(layout, tid, title=f"{layout.get('name') or 'Resume'} – {b['company'] or 'Resume'}"), "application/pdf", base + ".pdf"
    if fmt == "docx":
        return rr.render_docx(layout, tid), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", base + ".docx"
    if fmt == "txt":
        return rr.render_text(layout, tid).encode("utf-8"), "text/plain; charset=utf-8", base + ".txt"
    raise StudioError(400, "format must be pdf, docx or txt")


def bundle(db: Database, session: dict, build_id: int) -> tuple[bytes, str]:
    buf = io.BytesIO()
    name = ""
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for fmt in ("pdf", "docx", "txt"):
            data, _, filename = render_file(db, session, build_id, fmt, None)
            z.writestr(filename, data)
            name = filename.rsplit(".", 1)[0]
        b = _build_row(db, build_id)
        view = ats.recruiter_view(db, _job(db, b["job_id"]), _content(db, b["resume_id"]), b["template"])
        z.writestr(f"{name}_ATS_parsed_text.txt", view["text"])
    return buf.getvalue(), f"{name}.zip"


def cover_pdf(db: Database, session: dict, build_id: int) -> tuple[bytes, str]:
    require(db, session, "cover")
    from .cover import render_cover_letter, save_cover_letter
    b = _build_row(db, build_id)
    if not b["job_id"]:
        raise StudioError(400, "A matching cover letter needs a resume built for a specific job.")
    row = db.one("SELECT content FROM cover_letters WHERE owner_id=current_owner() AND job_id=? AND valid=1 ORDER BY id DESC LIMIT 1", (b["job_id"],))
    if row:
        letter = json.loads(row["content"])
    else:
        saved = save_cover_letter(db, b["job_id"], session["username"])
        if not saved["valid"]:
            raise StudioError(422, "The cover letter could not be backed by verified facts yet; verify more facts and try again.")
        letter = saved["content"]
    layout = rr.build_layout(db, _content(db, b["resume_id"]))
    data = rr.render_letter_pdf(layout, render_cover_letter(letter), b["template"])
    return data, rr.safe_filename(person_name(db, layout, session), b["company"]) + "_Cover_Letter.pdf"


def recruiter(db: Database, session: dict, build_id: int, tid: str | None) -> dict:
    b = _build_row(db, build_id)
    tid = tid if tid in rr.TEMPLATES else b["template"]
    view = ats.recruiter_view(db, _job(db, b["job_id"]), _content(db, b["resume_id"]), tid)
    view["heatmap"] = bool(PLANS[plan_name(db, session)]["heatmap"])
    if not view["heatmap"]:
        for k in view["keywords"]:
            k["forms"] = []
    return view


def score_text(db: Database, job_id: int | None, text: str) -> dict:
    text = (text or "").strip()
    if len(text) < 40:
        raise StudioError(400, "Paste the full resume text (at least a few lines).")
    job = _job(db, job_id)
    if job_id and not job:
        raise StudioError(404, "job not found")
    return ats.score_plain(db, job, text[:60000])


def propose_fact(db: Database, subject: str, job_id: int | None, actor: str) -> dict:
    subject = re.sub(r"\s+", " ", subject or "").strip()[:80]
    if len(subject) < 2:
        raise StudioError(400, "skill name is required")
    existing = db.one("SELECT id, status FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND lower(subject)=?", (subject.lower(),))
    if existing:
        return {"id": existing["id"], "status": existing["status"], "created": False}
    now = now_iso()
    with db.tx() as conn:
        fid = conn.execute("INSERT INTO candidate_facts (kind, subject, body, level, status, created_at) VALUES ('skill',?,'','listed','proposed',?)",
                           (subject, now)).lastrowid
        conn.execute("INSERT INTO fact_evidence (fact_id, source, quote, created_at) VALUES (?,?,?,?)",
                     (fid, "resume-studio", f"Proposed by {actor} from a job posting gap" + (f" (job #{job_id})" if job_id else "")
                      + ". Needs the candidate's confirmation before use.", now))
        db.audit(actor, "fact.propose", "fact", fid, json.dumps({"subject": subject, "source": "resume-studio"}), conn)
    return {"id": fid, "status": "proposed", "created": True}
