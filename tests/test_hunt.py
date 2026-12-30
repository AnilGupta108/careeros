import json

import pytest

from careeros.discovery.adapters import _annual
from careeros.fx import convert, get_rates
from careeros.hunt import slug_candidates, start_hunt
from careeros.matching import required_years, score_job

from test_core import client, db  # noqa: F401

FX = {"rates": {"USD": 1.0, "EUR": 0.93423, "INR": 92.31}}
JOB = {"title": "Python Engineer", "description": "Python", "location": "Remote", "remote": True}
PREFS = {"salary_floor": 1_200_000, "salary_currency": "INR"}


def _salary_part(result):
    return next(p for p in result["parts"] if p["component"] == "salary")


def test_salary_is_compared_in_the_candidates_currency():
    eur = score_job({**JOB, "salary_max": 75_000, "salary_currency": "EUR"}, {"python": "role"}, PREFS, FX)
    assert _salary_part(eur)["fraction"] == 1.0 and "INR" in _salary_part(eur)["reason"]
    usd = score_job({**JOB, "salary_max": 10_000, "salary_currency": "USD"}, {"python": "role"}, PREFS, FX)
    assert usd["verdict"] == "excluded"  # ≈ ₹9.2 lakh, below ₹12 lakh
    no_rate = score_job({**JOB, "salary_max": 9_000_000, "salary_currency": "JPY"}, {"python": "role"}, PREFS, FX)
    assert _salary_part(no_rate)["fraction"] is None and no_rate["verdict"] != "excluded"
    assert convert(100, "USD", "INR", FX) == pytest.approx(9231)


def test_salary_periods_are_annualised():
    assert _annual(5000, "monthly") == 60000 and _annual(50, "hourly") == 104000
    assert _annual(90000, "yearly") == 90000 and _annual(10, "per fortnight") is None


@pytest.mark.parametrize("text, years", [
    ("We need 5+ years of experience with Python.", 5),
    ("Experience: 3-5 years in backend roles", 3),
    ("Minimum 2 yrs experience. Company founded 40 years ago.", 2),
    ("Founded 12 years ago, we build tools.", None),
])
def test_required_years_reads_only_experience_requirements(text, years):
    assert required_years(text) == years


def test_experience_gap_scores_and_gates():
    skills = {"python": "role"}
    near = score_job({**JOB, "description": "Python. 3+ years of experience."}, skills, {"experience_years": 2})
    part = next(p for p in near["parts"] if p["component"] == "experience")
    assert part["fraction"] == 0.5 and near["verdict"] != "excluded"
    far = score_job({**JOB, "description": "Python. 8+ years of experience."}, skills, {"experience_years": 2})
    assert far["verdict"] == "excluded"
    senior = score_job({**JOB, "title": "Tech Lead Python Engineer"}, skills, {"experience_years": 2})
    part = next(p for p in senior["parts"] if p["component"] == "experience")
    assert part["fraction"] == 0.2 and "senior" in part["reason"] and senior["verdict"] != "excluded"
    plain = score_job(JOB, skills, {"experience_years": 2})
    assert not any(p["component"] == "experience" for p in plain["parts"])  # nothing stated: not scored


def test_fx_rates_are_cached_and_survive_outages(db):
    calls = []
    good = lambda: calls.append(1) or {"base": "USD", "date": "2026-12-18", "rates": FX["rates"], "fetched_at": "2026-12-21T00:00:00Z"}
    first = get_rates(db, fetch=good)
    assert first["rates"]["INR"] == 92.31
    db.execute("UPDATE settings SET value=? WHERE key='fx.rates'", (json.dumps({**first, "fetched_at": "2000-01-01T00:00:00Z"}),))
    stale = get_rates(db, fetch=lambda: (_ for _ in ()).throw(OSError("down")))
    assert stale["rates"]["INR"] == 92.31 and len(calls) == 1


def test_slug_candidates():
    assert slug_candidates("Hugging Face") == ["huggingface", "hugging-face"]
    assert slug_candidates("GitLab") == ["gitlab"]


def test_hunt_sets_preferences_sources_and_queues_company_scans(db, monkeypatch):
    out = start_hunt(db, {"companies": "Airbnb, GitLab\nAirbnb", "role": "Python Developer", "location": "India",
                          "experience_years": 2, "salary_min": 1200000, "salary_currency": "inr"}, "me")
    assert out["companies_queued"] == 2 and len(out["searches"]) == 4
    prefs = json.loads(db.one("SELECT value FROM settings WHERE key='matching.prefs'")["value"])
    assert prefs["target_titles"] == ["Python Developer"] and prefs["locations"] == ["India"]
    assert prefs["salary_floor"] == 1200000 and prefs["salary_currency"] == "INR" and prefs["experience_years"] == 2
    assert json.loads(db.one("SELECT value FROM settings WHERE key='autopilot.config'")["value"])["auto_prepare"] is True
    sources = {(s["provider"], s["tenant"]) for s in db.query("SELECT provider, tenant FROM job_sources")}
    assert sources == {("himalayas", "Python Developer@India"), ("jobicy", "Python@india"),
                       ("remotive", "Python Developer"), ("remoteok", "Python Developer@India")}
    kinds = [r["kind"] for r in db.query("SELECT kind FROM worker_jobs ORDER BY id")]
    assert kinds.count("discover") == 4 and kinds.count("scan_company") == 2 and "rescore" in kinds  # duplicate company deduped

    monkeypatch.setattr("careeros.hunt.probe_slug", lambda slug, company="": [{"provider": "greenhouse", "tenant": slug, "confirmed": True}]
                        if slug == "airbnb" else [])
    from careeros.api.app import make_handlers
    handler = make_handlers()["scan_company"]
    assert handler(db, {"name": "Airbnb"})["found"][0]["tenant"] == "airbnb"
    assert handler(db, {"name": "Unknown Co"})["found"] == []
    assert db.one("SELECT company FROM job_sources WHERE provider='greenhouse'")["company"] == "Airbnb"

    for bad in ({}, {"role": "x", "salary_currency": "XYZ"}, {"role": "x", "experience_years": "lots"}):
        with pytest.raises(ValueError):
            start_hunt(db, bad, "me")


def test_hunt_api_requires_operator_and_csrf(client):
    no_csrf = client.__class__(client.app, base_url="http://testserver", cookies=client.cookies)
    assert no_csrf.post("/api/hunt", json={"role": "Python Developer"}).status_code == 403
    assert client.post("/api/hunt", json={}).status_code == 400
    assert client.post("/api/hunt", json={"companies": "Airbnb", "role": "Python Developer"}).status_code == 200
    status = client.get("/api/hunt").json()
    assert status["companies"][0]["name"] == "Airbnb" and status["sources"] == 4 and status["pending_work"] >= 1
