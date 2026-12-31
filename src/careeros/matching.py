from __future__ import annotations

import json
import re
from functools import lru_cache

from .db import Database
from .fx import convert, get_rates
from .util import now_iso
from . import tenancy

FORMULA_VERSION = "2"

ALIASES: dict[str, list[str]] = {
    "javascript": ["js", "ecmascript"], "typescript": ["ts"], "python": ["py"], "golang": ["go lang"],
    "postgresql": ["postgres", "psql"], "kubernetes": ["k8s"], "node.js": ["node", "nodejs"],
    "c#": ["csharp", "c sharp"], "amazon web services": ["aws"], "google cloud": ["gcp"],
    "machine learning": ["ml"], "react": ["reactjs", "react.js"],
}
LEVEL_CREDIT = {"listed": 0.3, "project": 0.5, "role": 0.8, "production": 1.0}
DISPLAY = {
    "sql": "SQL", "css": "CSS", "html": "HTML", "nlp": "NLP", "llm": "LLM", "etl": "ETL", "sre": "SRE", "seo": "SEO",
    "sso": "SSO", "tdd": "TDD", "ios": "iOS", "sap": "SAP", "ci/cd": "CI/CD", "grpc": "gRPC", "graphql": "GraphQL",
    "fastapi": "FastAPI", "postgresql": "PostgreSQL", "mysql": "MySQL", "mongodb": "MongoDB", "javascript": "JavaScript",
    "typescript": "TypeScript", "node.js": "Node.js", "next.js": "Next.js", "pytorch": "PyTorch", "tensorflow": "TensorFlow",
    "scikit-learn": "scikit-learn", "numpy": "NumPy", "github actions": "GitHub Actions", "bigquery": "BigQuery",
    "power bi": "Power BI", "openapi": "OpenAPI", "oauth": "OAuth", "dbt": "dbt", "a/b testing": "A/B testing",
    "amazon web services": "Amazon Web Services", "devops": "DevOps", "websockets": "WebSockets", "c#": "C#", "c++": "C++",
}


def display(term: str) -> str:
    """Human-readable skill name for documents; matching stays case-insensitive."""
    t = term.strip()
    return DISPLAY.get(t.lower(), t if t != t.lower() else t[:1].upper() + t[1:])

# Single-letter "r" is too ambiguous for free-text matching, so it is deliberately absent.
SKILL_VOCAB = [
    "python", "java", "javascript", "typescript", "golang", "rust", "c++", "c#", "ruby", "php", "swift", "kotlin", "scala",
    "sql", "react", "angular", "vue", "node.js", "django", "flask", "fastapi", "spring", "rails", "next.js", "graphql",
    "grpc", "html", "css", "tailwind", "postgresql", "mysql", "mongodb", "redis", "elasticsearch", "kafka",
    "rabbitmq", "snowflake", "bigquery", "spark", "hadoop", "airflow", "dbt", "pandas", "numpy", "tensorflow", "pytorch",
    "scikit-learn", "machine learning", "deep learning", "nlp", "llm", "computer vision", "docker", "kubernetes",
    "terraform", "ansible", "jenkins", "github actions", "ci/cd", "amazon web services", "azure", "google cloud",
    "linux", "bash", "git", "microservices", "devops", "sre", "agile", "scrum", "jira", "figma", "tableau", "power bi",
    "excel", "salesforce", "sap", "selenium", "playwright", "cypress", "pytest", "junit", "react native", "flutter",
    "android", "ios", "unity", "blockchain", "solidity", "cybersecurity", "penetration testing", "oauth", "sso",
    "prometheus", "grafana", "datadog", "splunk", "etl", "data modeling", "data analysis", "statistics", "a/b testing",
    "product management", "project management", "seo", "customer success", "accounting", "recruiting",
    "technical writing", "ux research", "ui design", "embedded", "fpga", "matlab", "serverless",
    "lambda", "firebase", "supabase", "websockets", "openapi", "tdd", "system design",
]


def job_terms(text: str) -> list[str]:
    lowered = (text or "").lower()
    return [t for t in SKILL_VOCAB if _mentions(text, lowered, t)]


DEFAULT_WEIGHTS = {"skills": 55, "title": 20, "location": 15, "salary": 10, "experience": 15}
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs?)\b(?:[^.\n]{0,40}?\bexperience)?", re.I)
SENIOR_TITLE = re.compile(r"\b(senior|sr\.?|lead|staff|principal|head|director|architect|manager|vp)\b", re.I)


def required_years(text: str) -> int | None:
    """Smallest 'N years' requirement stated near 'experience' in a posting; None when not stated."""
    found = [int(m.group(1)) for m in YEARS_RE.finditer(text or "")
             if "experienc" in text[max(0, m.start() - 30):m.end() + 30].lower()]
    found = [n for n in found if 0 < n <= 25]
    return min(found) if found else None


DEFAULT_PREFS: dict = {
    "target_titles": [], "locations": [], "remote_ok": True, "salary_floor": None,
    "exclude_terms": [], "exclude_companies": [], "weights": DEFAULT_WEIGHTS,
}


def _canon_map() -> dict[str, str]:
    out = {}
    for canon, aliases in ALIASES.items():
        out[canon] = canon
        for a in aliases:
            out[a] = canon
    return out


CANON = _canon_map()


def canon(term: str) -> str:
    t = re.sub(r"\s+", " ", term.strip().lower())
    return CANON.get(t, t)


@lru_cache(maxsize=512)
def _term_re(term: str) -> re.Pattern:
    # The left-boundary check is done in _mentions: a leading lookbehind would stop the regex engine from
    # scanning quickly for the term's literal prefix.
    return re.compile(re.escape(term) + r"(?![A-Za-z0-9+#])", re.I)


_BOUNDARY = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+#")


def _bounded(text: str, form: str) -> bool:
    # Word-boundary match that also works for terms like c#, c++ and node.js (no substring hits: "java" != "javascript").
    return any(m.start() == 0 or text[m.start() - 1] not in _BOUNDARY for m in _term_re(form).finditer(text))


def mentions(text: str, term: str) -> bool:
    return _mentions(text, (text or "").lower(), term)


def _mentions(text: str, lowered: str, term: str) -> bool:
    canonical = canon(term)
    forms = {canonical, *ALIASES.get(canonical, [])}
    # Substring pre-check skips the (much slower) boundary regex for the common case where the term is absent.
    return any(f in lowered and _bounded(text, f) for f in forms)


def score_job(job: dict, verified_skills: dict[str, str], prefs: dict, fx: dict | None = None) -> dict:
    """Deterministic, explainable fit score. Unknown data is excluded from the denominator, never counted as a fail."""
    prefs = {**DEFAULT_PREFS, **prefs}
    weights = {**DEFAULT_WEIGHTS, **(prefs.get("weights") or {})}
    text = f"{job.get('title', '')}\n{job.get('description', '')}"
    title = job.get("title", "")
    parts: list[dict] = []
    gates: list[dict] = []

    for term in prefs["exclude_terms"]:
        if term and mentions(text, term):
            gates.append({"gate": f"excluded term '{term}'", "state": "fail"})
    if any(prefs["exclude_companies"]) and canon(job.get("company", "")) in {canon(c) for c in prefs["exclude_companies"]}:
        gates.append({"gate": "excluded company", "state": "fail"})

    skills = {canon(k): v for k, v in verified_skills.items()}
    lowered = text.lower()
    matched = {s: lvl for s, lvl in skills.items() if _mentions(text, lowered, s)}
    if skills:
        credit = sum(LEVEL_CREDIT.get(lvl, 0.3) for lvl in matched.values())
        parts.append({"component": "skills", "weight": weights["skills"],
                      "fraction": min(1.0, credit / max(2.0, min(len(skills), 8) * 0.4)),
                      "evidence": sorted(matched), "reason": f"{len(matched)} verified skills mentioned"})
    else:
        parts.append({"component": "skills", "weight": weights["skills"], "fraction": None,
                      "reason": "no verified skills; verify candidate facts"})

    targets = [t for t in prefs["target_titles"] if t]
    if targets:
        hit = [t for t in targets if mentions(title, t)]
        parts.append({"component": "title", "weight": weights["title"], "fraction": 1.0 if hit else 0.0,
                      "evidence": hit, "reason": "title matches target" if hit else "title not in targets"})

    loc = (job.get("location") or "").lower()
    if prefs["remote_ok"] and job.get("remote"):
        parts.append({"component": "location", "weight": weights["location"], "fraction": 1.0, "reason": "remote"})
    elif prefs["locations"] and loc:
        hit = any(l.lower() in loc for l in prefs["locations"])
        parts.append({"component": "location", "weight": weights["location"], "fraction": 1.0 if hit else 0.0,
                      "reason": "preferred location" if hit else "outside preferred locations"})
        if not hit:
            gates.append({"gate": "location", "state": "unknown" if job.get("remote") is None else "fail"})

    floor, top = prefs["salary_floor"], job.get("salary_max") or job.get("salary_min")
    if floor:
        want_ccy = (prefs.get("salary_currency") or "").upper()
        job_ccy = (job.get("salary_currency") or "").upper()
        offered = None
        if top is not None and want_ccy and job_ccy:
            offered = convert(top, job_ccy, want_ccy, fx)
        elif top is not None and not want_ccy:
            offered = top  # legacy preference without a currency: compare as entered
        if top is None:
            parts.append({"component": "salary", "weight": weights["salary"], "fraction": None, "reason": "salary undisclosed"})
        elif offered is None:
            parts.append({"component": "salary", "weight": weights["salary"], "fraction": None,
                          "reason": f"salary in {job_ccy or 'unknown currency'}; no exchange rate to compare"})
        else:
            ok = offered >= floor
            note = f" (≈{round(offered):,} {want_ccy})" if want_ccy and job_ccy != want_ccy else ""
            parts.append({"component": "salary", "weight": weights["salary"], "fraction": 1.0 if ok else 0.0,
                          "reason": ("meets floor" if ok else "below floor") + note})
            if not ok:
                gates.append({"gate": "salary below floor", "state": "fail"})

    years = prefs.get("experience_years")
    required = required_years(text)
    if required is None and job.get("ai_min_years"):
        required = int(job["ai_min_years"])  # AI-read requirement, already checked to be stated in the posting
    if years is not None and required is not None:
        gap = required - float(years)
        fraction = 1.0 if gap <= 0 else 0.5 if gap <= 1 else 0.0
        parts.append({"component": "experience", "weight": weights.get("experience", 15), "fraction": fraction,
                      "reason": f"asks {required}+ years; you have {years:g}"})
        if gap >= 3:
            gates.append({"gate": f"needs {required}+ years experience", "state": "fail"})
    elif years is not None and float(years) < 4 and SENIOR_TITLE.search(title):
        parts.append({"component": "experience", "weight": weights.get("experience", 15), "fraction": 0.2,
                      "reason": f"title suggests a senior role; posting states no years; you have {years:g}"})

    scored = [p for p in parts if p["fraction"] is not None]
    total = sum(p["weight"] for p in scored)
    score = round(100 * sum(p["weight"] * p["fraction"] for p in scored) / total, 1) if total else 0.0
    failed = [g for g in gates if g["state"] == "fail"]
    unknown = [g for g in gates if g["state"] == "unknown"]
    skills_scored = any(p["component"] == "skills" and p["fraction"] is not None for p in parts)
    verdict = "excluded" if failed else ("review" if unknown or not total or not skills_scored else ("strong" if score >= 70 else "possible" if score >= 40 else "weak"))
    return {"score": score if not failed else 0.0, "verdict": verdict, "parts": parts, "gates": gates}


def verified_skill_levels(db: Database) -> dict[str, str]:
    rows = db.query("SELECT subject, level FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified'")
    return {r["subject"]: r["level"] for r in rows}


def get_prefs(db: Database) -> dict:
    return tenancy.get_setting(db, "matching.prefs", dict(DEFAULT_PREFS))


def rescore_all(db: Database) -> int:
    skills, prefs = verified_skill_levels(db), get_prefs(db)
    fx = get_rates(db) if prefs.get("salary_floor") and prefs.get("salary_currency") else None
    count = 0
    with db.tx() as conn:
        # Stream in batches: the shared catalogue can hold far more jobs than fit comfortably in memory.
        cursor = conn.execute("SELECT j.*, json_extract(a.analysis, '$.min_years_experience') AS ai_min_years FROM jobs j "
                              "LEFT JOIN job_analysis a ON a.job_id=j.id AND a.content_hash=j.content_hash WHERE j.status!='closed'")
        while batch := cursor.fetchmany(500):
            for row in batch:
                job = dict(row)
                count += 1
                result = score_job(job, skills, prefs, fx)
                conn.execute("INSERT INTO job_scores (owner_id,job_id,score,verdict,breakdown,formula_version,scored_at) "
                             "VALUES (current_owner(),?,?,?,?,?,?) ON CONFLICT(owner_id,job_id) DO UPDATE SET score=excluded.score,"
                             " verdict=excluded.verdict, breakdown=excluded.breakdown, formula_version=excluded.formula_version,"
                             " scored_at=excluded.scored_at",
                             (job["id"], result["score"], result["verdict"], json.dumps(result), FORMULA_VERSION, now_iso()))
    return count
