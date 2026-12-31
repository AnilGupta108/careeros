from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from urllib.parse import urlsplit

from .db import Database
from .fx import convert, get_rates
from .util import now_iso
from . import tenancy

FORMULA_VERSION = "4"

ALIASES: dict[str, list[str]] = {
    "javascript": ["js", "ecmascript"], "typescript": ["ts"], "python": ["py"], "golang": ["go lang"],
    "postgresql": ["postgres", "psql"], "kubernetes": ["k8s"], "node.js": ["node", "nodejs"],
    "c#": ["csharp", "c sharp"], "amazon web services": ["aws"], "google cloud": ["gcp"],
    "machine learning": ["ml"], "react": ["reactjs", "react.js"],
}
LEVEL_CREDIT = {"listed": 0.3, "project": 0.5, "role": 0.8, "production": 1.0}
DISPLAY = {
    "sql": "SQL", "go": "Go", "rest": "REST", "css": "CSS", "html": "HTML", "nlp": "NLP", "llm": "LLM", "etl": "ETL", "sre": "SRE", "seo": "SEO",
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
    terms = [t for t in SKILL_VOCAB if t not in ("golang",) and _mentions(text, lowered, t)]
    if _go_mention(text):
        terms.append("go")
    if _rest_mention(text):
        terms.append("rest")
    return terms


DEFAULT_WEIGHTS = {"skills": 55, "title": 20, "location": 15, "salary": 10, "experience": 15, "freshness": 5, "timezone": 5}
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
    # Optional hard constraints / soft signals (all off until the user sets them):
    "work_authorization": [],  # countries the candidate may work in without sponsorship, e.g. ["India"]
    "needs_sponsorship": False, "salary_strict": False, "timezone": "", "blocked_domains": [],
}

# Region aliases for hard location checks. Lower-case; matched on word boundaries against the job's location text.
REGIONS: dict[str, list[str]] = {
    "india": ["india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "delhi", "new delhi", "ncr", "gurgaon",
              "gurugram", "noida", "chennai", "kolkata", "ahmedabad", "kochi", "jaipur", "chandigarh", "indore",
              "coimbatore", "thiruvananthapuram", "trivandrum", "mysore", "mysuru", "bhubaneswar", "nagpur", "visakhapatnam"],
    "united states": ["united states", "usa", "u.s.", "u.s.a.", "us", "america", "sunnyvale", "bellevue", "seattle",
                      "san francisco", "sf", "bay area", "new york", "nyc", "boston", "austin", "chicago", "los angeles",
                      "mountain view", "palo alto", "menlo park", "san jose", "redmond", "denver", "atlanta", "dallas",
                      "houston", "miami", "washington", "portland", "san diego", "pittsburgh", "philadelphia", "raleigh",
                      "salt lake city", "phoenix", "minneapolis", "detroit", "nashville", "california", "texas",
                      "massachusetts", "virginia", "colorado", "florida", "georgia", "illinois", "oregon", "utah",
                      "north carolina", "new jersey", "pennsylvania", "ohio", "michigan", "minnesota", "arizona"],
    "canada": ["canada", "toronto", "vancouver", "montreal", "ottawa", "calgary", "waterloo", "ontario", "quebec",
               "british columbia", "alberta"],
    "united kingdom": ["united kingdom", "uk", "england", "scotland", "wales", "london", "manchester", "edinburgh",
                       "cambridge", "oxford", "bristol", "belfast", "glasgow", "leeds"],
    "philippines": ["philippines", "manila", "makati", "taguig", "cebu", "quezon city", "pasig", "bgc"],
    "germany": ["germany", "deutschland", "berlin", "munich", "m?nchen", "hamburg", "frankfurt", "cologne", "stuttgart"],
    "europe": ["europe", "eu", "emea"],
    "singapore": ["singapore"], "australia": ["australia", "sydney", "melbourne", "brisbane", "perth"],
    "netherlands": ["netherlands", "amsterdam", "rotterdam"], "ireland": ["ireland", "dublin"],
    "france": ["france", "paris"], "spain": ["spain", "madrid", "barcelona"], "poland": ["poland", "warsaw", "krakow"],
    "brazil": ["brazil", "s?o paulo", "sao paulo"], "mexico": ["mexico", "mexico city"], "japan": ["japan", "tokyo"],
    "united arab emirates": ["uae", "united arab emirates", "dubai", "abu dhabi"], "israel": ["israel", "tel aviv"],
    "latam": ["latam", "latin america"], "apac": ["apac", "asia pacific"],
}
EUROPE = {"germany", "united kingdom", "netherlands", "ireland", "france", "spain", "poland"}
REGION_PARENTS = {**{r: {"europe"} for r in EUROPE}, "brazil": {"latam"}, "mexico": {"latam"}, "india": {"apac"},
                  "singapore": {"apac"}, "australia": {"apac"}, "japan": {"apac"}, "philippines": {"apac"}}
US_STATE_RE = re.compile(r",\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|"
                         r"NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b")
ANYWHERE = {"anywhere", "worldwide", "global", "any", "any location", "remote worldwide", "work from anywhere", "earth"}
WORLDWIDE_RE = re.compile(r"\b(anywhere|worldwide|global(ly)?|work from anywhere|all countries|any country)\b", re.I)
REMOTE_WORD_RE = re.compile(r"\b(remote|wfh|work from home|distributed|telecommute)\b", re.I)
WORK_AUTH_RE = {
    "united states": re.compile(r"(authori[sz]ed to work in the (u\.?s\.?a?|united states)|u\.?s\.? citizens? only|"
                                r"must be (a )?u\.?s\.? (citizen|person)|(active|current) (security )?clearance|"
                                r"green card|must (live|reside|be located) in the (u\.?s|united states))", re.I),
    "united kingdom": re.compile(r"(right to work in the (uk|united kingdom)|must (live|reside|be located) in the (uk|united kingdom))", re.I),
    "canada": re.compile(r"(authori[sz]ed to work in canada|must (live|reside|be located) in canada)", re.I),
    "india": re.compile(r"(authori[sz]ed to work in india|must (live|reside|be located) in india)", re.I),
}
NO_SPONSORSHIP_RE = re.compile(r"(no|not|unable to|cannot|can't|won't|will not)\s+(provide\s+|offer\s+)?(visa\s+)?sponsor", re.I)
TZ_OFFSETS = {"pst": -8, "pdt": -7, "pt": -8, "pacific": -8, "mst": -7, "mt": -7, "mountain": -7, "cst": -6, "ct": -6,
              "central": -6, "est": -5, "edt": -4, "et": -5, "eastern": -5, "gmt": 0, "utc": 0, "bst": 1, "cet": 1, "cest": 2,
              "ist": 5.5, "sgt": 8, "jst": 9, "aest": 10}
TZ_RE = re.compile(r"\b(pst|pdt|pt|mst|mt|cst|ct|est|edt|et|gmt|bst|cet|cest|ist|sgt|jst|aest|pacific|mountain|central|eastern)"
                   r"\b[^.\n]{0,25}\b(time|hours|timezone|time zone|overlap)", re.I)
MISSING_SKILLS_LIMIT = 12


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


_GO_TOKEN = re.compile(r"(?<![A-Za-z0-9+#])go(?![A-Za-z0-9+#])", re.I)
_REST_TOKEN = re.compile(r"(?<![A-Za-z0-9+#])rest(?![A-Za-z0-9+#])", re.I)
_SKILL_LIST_LABEL = re.compile(r"^\s*(?:technical\s+)?(?:skills?|languages?|technology|tech\s+stack|tooling)\s*:", re.I)
_GO_EXPERIENCE = re.compile(r"\b(?:experience|experienced|proficien(?:t|cy)|expertise|knowledge|worked|working|work|built|building|developed|developing|programming|using)(?:\s+(?:with|in|on|using))?\s+(?:the\s+)?go\b(?![-\w])", re.I)
_REST_EXPERIENCE = re.compile(r"\b(?:experience|experienced|proficien(?:t|cy)|expertise|knowledge|worked|working|work|built|building|developed|developing|using)(?:\s+(?:with|in|on|using))?\s+rest\b(?![-\w])", re.I)


def _line_skill_list(text: str, match: re.Match, term: str) -> bool:
    start = max(text.rfind("\n", 0, match.start()), text.rfind("\r", 0, match.start())) + 1
    end = min([i for i in (text.find("\n", match.end()), text.find("\r", match.end())) if i >= 0] or [len(text)])
    line = text[start:end]
    previous = text[:start].rstrip().splitlines()
    previous = previous[-1] if previous else ""
    parts = re.split(r"[,;|/]", line)
    selected = next((part.strip() for part in parts if re.search(r"(?<![A-Za-z0-9+#])" + re.escape(term) + r"(?![A-Za-z0-9+#])", part, re.I)), "")
    if not selected:
        return False
    stripped = re.sub(r"^\s*(?:technical\s+)?(?:skills?|languages?|technology|tech\s+stack|tooling)\s*:\s*", "", line, flags=re.I)
    pieces = [part.strip() for part in re.split(r"[,;|/]", stripped) if part.strip()]
    selected_item = next((part for part in pieces if re.search(r"(?<![A-Za-z0-9+#])" + re.escape(term) + r"(?![A-Za-z0-9+#])", part, re.I)), "")
    if not re.fullmatch(r"\s*" + re.escape(term) + r"\s*", selected_item, re.I):
        return False
    if _SKILL_LIST_LABEL.match(line):
        return True
    if (re.fullmatch(r"\s*" + re.escape(term) + r"\s*", line, re.I)
            and re.fullmatch(r"\s*(?:technical\s+)?(?:skills?|languages?|technology|tech\s+stack|tooling)\s*:?\s*", previous, re.I)):
        return True
    return len(pieces) > 1 and any(_mentions(piece, piece.lower(), candidate) for piece in pieces if piece.lower() != term.lower()
                                   for candidate in SKILL_VOCAB if candidate not in ("golang",))


def _go_mention(text: str) -> bool:
    text = text or ""
    lowered = text.lower()
    if re.search(r"\bgolang\b|\bgo\s+lang(?:uage)?\b|\bgo\s*\(\s*golang\s*\)", lowered):
        return True
    if _GO_EXPERIENCE.search(text) or re.search(r"\bgo\s+(?:language|programming|developer|engineer|services|backend)\b", text, re.I):
        return True
    return any(_line_skill_list(text, m, "go") for m in _GO_TOKEN.finditer(text))


def _rest_mention(text: str) -> bool:
    text = text or ""
    if re.search(r"\brestful\b|\brest\s+apis?\b", text, re.I):
        return True
    if _REST_EXPERIENCE.search(text):
        return True
    for match in _REST_TOKEN.finditer(text):
        after = text[match.end():]
        if re.match(r"\s+(?:of|assured)\b", after, re.I):
            continue
        if match.group(0).isupper() or _line_skill_list(text, match, "rest"):
            return True
    return False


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
    if canonical == "go":
        return _go_mention(text)
    if canonical == "rest":
        return _rest_mention(text)
    forms = {canonical, *ALIASES.get(canonical, [])}
    # Substring pre-check skips the (much slower) boundary regex for the common case where the term is absent.
    return any(f in lowered and _bounded(text, f) for f in forms)


@lru_cache(maxsize=2048)
def regions_in(text: str) -> frozenset:
    """Regions named in a location string (cities/states/countries), via word-boundary aliases."""
    lowered = f" {(text or '').lower()} "
    found = set()
    for region, aliases in REGIONS.items():
        for alias in aliases:
            if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", lowered):
                found.add(region)
                break
    if US_STATE_RE.search(text or ""):
        found.add("united states")
    return frozenset(found)


def _region_ok(job_regions: frozenset, wanted: set) -> bool:
    """A job in a wanted region (or its sub-region), or open to a whole area containing a wanted region (EMEA, APAC)."""
    for region in job_regions:
        if region in wanted or REGION_PARENTS.get(region, set()) & wanted:
            return True
        if any(region in REGION_PARENTS.get(w, set()) for w in wanted):
            return True
    return False


def location_prefs(prefs: dict) -> tuple[list[str], bool, set]:
    """(explicit place terms, anywhere?, wanted regions). 'Anywhere'/'Worldwide'/'Remote' never become literal places."""
    places, anywhere = [], False
    for raw in prefs.get("locations") or []:
        term = str(raw or "").strip()
        low = term.lower()
        if not term:
            continue
        if low in ANYWHERE:
            anywhere = True
        elif low in ("remote", "remote only", "wfh"):
            continue  # a remote preference is expressed by remote_ok, not as a place
        else:
            places.append(term)
    wanted = set()
    for term in places:
        wanted |= regions_in(term)
    return places, anywhere or not places, wanted


def _age_days(job: dict) -> float | None:
    for key in ("posted_at", "first_seen_at"):
        value = job.get(key)
        if not value:
            continue
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            continue
        dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)
    return None


def _tz_offset(value: str) -> float | None:
    v = (value or "").strip().lower()
    if not v:
        return None
    if v in TZ_OFFSETS:
        return TZ_OFFSETS[v]
    m = re.match(r"^(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$", v)
    if m:
        hours = int(m.group(2)) + int(m.group(3) or 0) / 60
        return hours if m.group(1) == "+" else -hours
    if "kolkata" in v or "india" in v:
        return 5.5
    return None


def _host(url: str | None) -> str:
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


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

    blocked = [d.strip().lower().lstrip("@.") for d in prefs.get("blocked_domains") or [] if str(d).strip()]
    if blocked:
        hosts = {_host(job.get("url")), _host(job.get("apply_url"))} - {""}
        if any(h == d or h.endswith("." + d) for h in hosts for d in blocked):
            gates.append({"gate": "blocked domain", "state": "fail"})

    raw_loc = job.get("location") or ""
    loc = raw_loc.lower()
    places, anywhere, wanted = location_prefs(prefs)
    job_regions = regions_in(raw_loc)
    is_remote = bool(job.get("remote")) or bool(REMOTE_WORD_RE.search(raw_loc))
    worldwide = bool(WORLDWIDE_RE.search(raw_loc))
    location_part = None
    remote_words = {str(t or "").strip().lower() for t in prefs.get("locations") or []} & {"remote", "remote only", "wfh"}
    remote_only = bool(prefs.get("remote_only")) or (bool(remote_words) and not places)
    if anywhere and remote_only and not is_remote:
        location_part = (0.0, "on-site, but you want remote only")
        gates.append({"gate": "location: remote only", "state": "unknown" if job.get("remote") is None and not loc else "fail"})
    elif anywhere:
        if is_remote and prefs["remote_ok"]:
            location_part = (1.0, "remote")
    else:
        place_hit = any(p.lower() in loc for p in places) or (bool(wanted) and _region_ok(job_regions, wanted))
        if place_hit:
            location_part = (1.0, "preferred location" + (" (remote)" if is_remote else ""))
        elif is_remote and prefs["remote_ok"]:
            if worldwide or not job_regions:
                location_part = (1.0 if worldwide else 0.8, "remote, open worldwide" if worldwide else "remote; region not stated")
            else:
                names = ", ".join(sorted(job_regions))[:80]
                location_part = (0.0, f"remote but limited to {names}")
                gates.append({"gate": f"location: remote limited to {names}", "state": "fail"})
        elif loc:
            location_part = (0.0, "outside preferred locations")
            unknown = job.get("remote") is None and not job_regions
            gates.append({"gate": "location", "state": "unknown" if unknown else "fail"})
    if location_part:
        parts.append({"component": "location", "weight": weights["location"], "fraction": location_part[0],
                      "reason": location_part[1]})

    authorized = {r for a in prefs.get("work_authorization") or [] for r in regions_in(str(a))}
    if authorized:
        for region, pattern in WORK_AUTH_RE.items():
            if region not in authorized and pattern.search(text):
                gates.append({"gate": f"work authorization: {region}", "state": "fail"})
                break
    if prefs.get("needs_sponsorship") and NO_SPONSORSHIP_RE.search(text):
        gates.append({"gate": "no visa sponsorship", "state": "fail"})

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

    age = _age_days(job)
    if age is not None:
        fresh = 1.0 if age <= 7 else 0.8 if age <= 14 else 0.5 if age <= 30 else 0.2
        parts.append({"component": "freshness", "weight": weights.get("freshness", 5), "fraction": fresh,
                      "reason": f"posted {int(age)} day(s) ago" + (" (stale)" if age > 30 else "")})

    mine = _tz_offset(prefs.get("timezone") or "")
    if mine is not None:
        found = [TZ_OFFSETS[m.group(1).lower()] for m in TZ_RE.finditer(text)]
        if found:
            gap = min(abs(mine - off) for off in found)
            parts.append({"component": "timezone", "weight": weights.get("timezone", 5),
                          "fraction": 1.0 if gap <= 3 else 0.5 if gap <= 6 else 0.1,
                          "reason": f"asks for hours {gap:g}h from your time zone"})

    scored = [p for p in parts if p["fraction"] is not None]
    total = sum(p["weight"] for p in scored)
    score = round(100 * sum(p["weight"] * p["fraction"] for p in scored) / total, 1) if total else 0.0
    failed = [g for g in gates if g["state"] == "fail"]
    unknown = [g for g in gates if g["state"] == "unknown"]
    skills_scored = any(p["component"] == "skills" and p["fraction"] is not None for p in parts)
    verdict = "excluded" if failed else ("review" if unknown or not total or not skills_scored else ("strong" if score >= 70 else "possible" if score >= 40 else "weak"))
    if unknown and score >= 100:
        score = 99.0  # an unverified hard constraint never shows as a perfect match
    pct = {p["component"]: (None if p["fraction"] is None else round(100 * p["fraction"])) for p in parts}
    wanted_terms = {canon(t) for t in job_terms(text)}
    missing = sorted(t for t in wanted_terms if t not in skills)[:MISSING_SKILLS_LIMIT]
    summary = {k: pct.get(k) for k in ("skills", "experience", "location", "salary", "freshness", "title", "timezone")}
    summary.update({"matched_skills": sorted(matched), "missing_skills": [display(t) for t in missing],
                    "hard_fail": [g["gate"] for g in failed], "needs_check": [g["gate"] for g in unknown]})
    return {"score": score if not failed else 0.0, "verdict": verdict, "parts": parts, "gates": gates, "summary": summary}


def verified_skill_levels(db: Database) -> dict[str, str]:
    rows = db.query("SELECT subject, level FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified'")
    return {r["subject"]: r["level"] for r in rows}


def clean_weights(weights: object) -> dict:
    """Validate user-tuned component weights (0-100 each, at least one above zero); missing components keep defaults."""
    if not isinstance(weights, dict):
        raise ValueError("weights must be an object")
    unknown = set(weights) - set(DEFAULT_WEIGHTS)
    if unknown:
        raise ValueError(f"unknown weight components: {sorted(unknown)}")
    out = dict(DEFAULT_WEIGHTS)
    for k, v in weights.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
            raise ValueError(f"weight '{k}' must be a number from 0 to 100")
        out[k] = round(float(v), 1)
    if not any(out.values()):
        raise ValueError("at least one weight must be above zero")
    return out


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
