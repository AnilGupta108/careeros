import io
import zipfile

import pytest
from docx import Document

from careeros import resume_render as rr
from careeros import studio, tenancy
from careeros.studio import StudioError
from test_core import add_job, client, db, fact  # noqa: F401  (fixtures)

ADMIN = {"username": "admin", "role": "admin"}
DESC = "We need Python, SQL, Docker, Kubernetes and AWS.\nNice to have: Rust, Go"


def seed(db):
    fact(db, "contact", "Name: Asha Rao")
    fact(db, "contact", "Email: asha@example.com")
    fact(db, "contact", "Phone: +91 98765 43210")
    for s in ("Python", "SQL", "Docker", "Kubernetes", "FastAPI"):
        fact(db, "skill", s)
    fact(db, "experience", "Senior Engineer, Acme Corp (Jan 2020 - Present)",
         "Built Python APIs with FastAPI serving 2M requests/day\nI was responsible for migrating SQL databases\n"
         "Responsible for Docker images")
    fact(db, "education", "B.Tech Computer Science, IIT Delhi (2014 - 2018)")
    fact(db, "skill", "Rust", status="proposed")
    return add_job(db, title="Senior Python Engineer", company="Acme", description=DESC)


def seed_rich(db):
    job = seed(db)
    for s in ("Git", "Linux", "REST", "PostgreSQL"):
        fact(db, "skill", s)
    verbs = ["Designed", "Reviewed", "Documented", "Mentored", "Planned", "Automated", "Improved", "Tested"]
    for n, org in enumerate(("Globex", "Initech", "Umbrella")):
        body = "\n".join(f"{v} the {org} platform services, working closely with product managers and support teams to keep releases predictable"
                         for v in verbs)
        fact(db, "experience", f"Engineer, {org} ({2010 + n * 3} - {2013 + n * 3})", body)
    return job


def seed_mid(db):
    fact(db, "contact", "Name: Asha Rao")
    fact(db, "contact", "Email: asha@example.com")
    for s in ("Python", "SQL", "Docker", "Kubernetes", "FastAPI", "Git", "Linux", "PostgreSQL", "Go", "REST", "Redis", "TypeScript"):
        fact(db, "skill", s)
    for n, org in enumerate(("Globex", "Initech", "Umbrella")):
        bullets = [
            "Built Python API services with SQL for internal reporting systems",
            "Designed Docker deployments with Kubernetes for service releases",
            "Integrated REST APIs with PostgreSQL-backed application workflows",
            "Reviewed Git changes and documented Linux operational procedures",
        ]
        fact(db, "experience", f"Backend Engineer, {org} ({2018 + n * 2} - {2020 + n * 2})", "\n".join(bullets))
    fact(db, "project", "Inventory API, Globex (2023)", "Built a Redis-backed inventory service with TypeScript and Go")
    fact(db, "education", "B.Sc. Computer Science, State University (2014 - 2018)")
    return add_job(db, title="Senior Backend Engineer", company="Acme",
                   description="Required skills: Python, SQL, Docker, Kubernetes, AWS, Rust, Go, REST APIs.\nNice to have: Terraform")


def test_thin_resume_is_flagged_and_never_padded_with_invented_text(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    assert b["report"]["stats"]["words"] < 360
    assert any(c["id"] == "words" and c["level"] != "ok" for c in b["report"]["checks"])
    assert any(c["id"] == "content_depth" and c["score"] < 100 for c in b["report"]["components"])
    assert "Rust" not in rr.render_text(b["layout"], "jake")


def test_optimise_grows_to_360_words_and_95_from_verified_facts(db):
    job = seed_rich(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    preview = studio.optimise_preview(db, ADMIN, b["id"])
    full = studio.optimise(db, ADMIN, b["id"], [g["display"] for g in preview["gaps"]])
    assert full["build"]["report"]["stats"]["words"] >= 360
    assert full["build"]["report"]["stats"]["pages"] == 1
    assert full["after"] >= 95 and full["target_met"]


def test_word_tier_suggestions_grow_with_verified_facts_and_stay_optional(db):
    job = seed_rich(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    tiers = [s for s in b["suggestions"] if s["kind"] == "expand"]
    words = b["report"]["stats"]["words"]
    assert all(t["patch"]["op"] == "expand_content" for t in tiers)
    if tiers:
        r = studio.apply(db, ADMIN, b["id"], [tiers[-1]["id"]])
        assert r["build"]["report"]["stats"]["words"] > words
    preview = studio.optimise_preview(db, ADMIN, b["id"])
    full = studio.optimise(db, ADMIN, b["id"], [g["display"] for g in preview["gaps"]])
    assert full["build"]["report"]["stats"]["words"] < 420


def test_build_uses_only_verified_facts_and_reports_gaps(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    text = rr.render_text(b["layout"], "jake")
    assert "Asha Rao" in text and "Kubernetes" in text
    assert "Rust" not in text and "AWS" not in text and "Amazon" not in text
    gaps = [s for s in b["suggestions"] if s["kind"] == "gap"]
    assert gaps and all(not s["applicable"] and s["needs_confirmation"] for s in gaps)
    assert all(s["impact_basis"] == "attested_projection" and s["impact"] is not None and s["projected_after"] is not None for s in gaps)
    assert {m["display"] for m in b["report"]["missing"]} >= {"Rust"}
    assert 0 < b["score"] <= 100 and b["report"]["approximate"] is True


def test_safe_suggestion_impact_matches_the_full_score_delta(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    suggestion = next(s for s in b["suggestions"] if s["applicable"] and s["kind"] == "verb")
    assert suggestion["impact_basis"] == "full_score"
    applied = studio.apply(db, ADMIN, b["id"], [suggestion["id"]])
    assert suggestion["impact"] == round(applied["after"] - applied["before"], 1)
    assert suggestion["projected_after"] == applied["after"]


@pytest.mark.parametrize("profile", ["sparse", "rich", "mid"])
def test_optimise_score_projections_match_attested_results(db, profile):
    job = seed_mid(db) if profile == "mid" else seed_rich(db) if profile == "rich" else seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    fact_count = db.one("SELECT count(*) n FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill'")["n"]
    version_count = db.one("SELECT count(*) n FROM studio_versions WHERE build_id=?", (b["id"],))["n"]
    p = studio.optimise_preview(db, ADMIN, b["id"])
    assert db.one("SELECT count(*) n FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill'")["n"] == fact_count
    assert db.one("SELECT count(*) n FROM studio_versions WHERE build_id=?", (b["id"],))["n"] == version_count
    assert p["verified_ceiling"] == p["projected"]
    assert p["ceiling_basis"] == "safe_fixes_with_current_verified_facts"
    safe_score = b["score"]
    if p["changes"]:
        safe_score = studio.optimise(db, ADMIN, b["id"], [])['after']
    assert abs(p["projected"] - safe_score) <= 0.5
    full = studio.optimise(db, ADMIN, b["id"], [g["display"] for g in p["gaps"]])
    assert abs(p["with_gaps"] - full["after"]) <= 0.5
    assert full["gaps"] == []


def test_apply_suggestions_rewrites_weak_bullets_and_versions(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    ids = [s["id"] for s in b["suggestions"] if s["applicable"]]
    r = studio.apply(db, ADMIN, b["id"], ids)
    bullets = [x["text"] for s in r["build"]["content"]["sections"] for x in s["bullets"]]
    assert "Migrated SQL databases" in bullets and "Owned Docker images" in bullets
    assert r["after"] >= r["before"] - 1 and r["build"]["version"] == 2
    assert any(d["op"] == "+" for d in r["diff"])
    reverted = studio.revert(db, ADMIN, b["id"], 1)
    assert reverted["version"] == 3
    assert "I was responsible for migrating SQL databases" in [x["text"] for s in reverted["content"]["sections"] for x in s["bullets"]]


def test_edit_rejects_invented_numbers_and_skills(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    exp = next(i for i, s in enumerate(b["content"]["sections"]) if s["kind"] == "experience")
    for bad in ("Cut AWS costs by 95%", "Built Rust services"):
        with pytest.raises(StudioError) as e:
            studio.edit(db, ADMIN, b["id"], {"sections": [{"src": exp, "bullets": [{"src": None, "text": bad}]}]})
        assert e.value.status == 422
    ok = studio.edit(db, ADMIN, b["id"], {"sections": [{"src": exp, "bullets": [{"src": 0, "text": "Shipped Python APIs with FastAPI serving 2M requests/day"}]}]})
    assert ok["build"]["version"] == 2


def test_propose_fact_creates_unverified_fact_only(db):
    job = seed(db)
    r = studio.propose_fact(db, "AWS", job["id"], "admin")
    assert r == {"id": r["id"], "status": "proposed", "created": True}
    assert db.one("SELECT status FROM candidate_facts WHERE id=?", (r["id"],))["status"] == "proposed"
    assert studio.propose_fact(db, "aws", job["id"], "admin")["created"] is False


def test_pdf_is_text_based_and_parses_cleanly_for_every_template(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    for tid in rr.TEMPLATES:
        data, media, name = studio.render_file(db, ADMIN, b["id"], "pdf", tid)
        assert data.startswith(b"%PDF") and media == "application/pdf" and name == "Asha_Rao_Acme.pdf"
        text, pages = rr.pdf_text(data)
        lines = text.splitlines()
        assert lines[0].strip() == "Asha Rao" and pages == 1
        assert "\x7f" not in text and "( )" not in text and "Kubernetes" in text
    view = studio.recruiter(db, ADMIN, b["id"], None)
    assert view["fields"]["email"] == "asha@example.com" and view["fields"]["phone"].startswith("+91")


def test_docx_and_bundle_round_trip(db):
    job = seed(db)
    b = studio.build(db, ADMIN, job["id"], "modern", False)
    data, _, name = studio.render_file(db, ADMIN, b["id"], "docx", None)
    assert name.endswith(".docx") and "Kubernetes" in "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    blob, zname = studio.bundle(db, ADMIN, b["id"])
    names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
    assert zname == "Asha_Rao_Acme.zip" and {"Asha_Rao_Acme.pdf", "Asha_Rao_Acme.docx", "Asha_Rao_Acme_ATS_parsed_text.txt"} <= set(names)


def test_safe_filename():
    assert rr.safe_filename("Asha Rao", "Acme, Inc. / India") == "Asha_Rao_Acme_Inc_India"
    assert rr.safe_filename("", "") and "/" not in rr.safe_filename("a/b", "c\\d")


def test_free_plan_limits_and_locks(db):
    job = seed(db)
    db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('fiona','x','operator','x')")
    user = {"username": "fiona", "role": "operator"}
    assert studio.plan_name(db, user) == "free"
    with pytest.raises(StudioError) as e:
        studio.build(db, user, job["id"], "mono", False)
    assert e.value.status == 402
    b = studio.build(db, user, job["id"], "jake", False)
    ids = [s["id"] for s in b["suggestions"] if s["applicable"]]
    assert len(ids) >= 2
    with pytest.raises(StudioError) as e:
        studio.apply(db, user, b["id"], ids)
    assert e.value.status == 402
    assert studio.apply(db, user, b["id"], ids[:1])["build"]["version"] == 2
    with pytest.raises(StudioError) as e:
        studio.compare(db, user, b["id"], 1, 2)
    assert e.value.status == 402
    studio.build(db, user, job["id"], "jake", False)
    studio.build(db, user, job["id"], "jake", False)
    with pytest.raises(StudioError) as e:
        studio.build(db, user, job["id"], "jake", False)
    assert e.value.status == 429


def test_studio_http_routes_and_inline_pdf_framing(client):
    d = client.app.state.db
    job = seed(d)
    r = client.post("/api/studio/build", json={"job_id": job["id"], "template": "jake"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    pdf = client.get(f"/api/studio/builds/{bid}/file/pdf?inline=1")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-disposition"].startswith("inline") and pdf.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in pdf.headers["content-security-policy"]
    att = client.get(f"/api/studio/builds/{bid}/file/docx")
    assert att.headers["content-disposition"].startswith("attachment") and att.headers["x-frame-options"] == "DENY"
    assert client.get("/api/health").headers["x-frame-options"] == "DENY"
    assert client.post(f"/api/studio/builds/{bid}/apply", json={"suggestion_ids": ["nope"]}).status_code == 409
    assert client.get("/api/studio/builds").json()[0]["id"] == bid
    assert client.put("/api/studio/plan", json={"username": "admin", "plan": "free"}).json()["plan"] == "free"
    assert client.post("/api/studio/build", json={"job_id": job["id"], "template": "executive"}).status_code == 402
    assert client.get("/api/studio/templates/jake/sample.pdf").content.startswith(b"%PDF")


def test_optimise_applies_everything_and_reaches_target_only_with_confirmed_skills(db):
    job = seed_rich(db)
    b = studio.build(db, ADMIN, job["id"], "jake", False)
    p = studio.optimise_preview(db, ADMIN, b["id"])
    assert p["allowed"] and p["with_gaps"] >= p["projected"] >= p["before"]
    assert all(not g["applicable"] and g["needs_confirmation"] for g in p["gaps"])
    assert p["verified_ceiling"] == p["projected"] and p["ceiling_basis"] == "safe_fixes_with_current_verified_facts"
    assert {g["display"] for g in p["gaps"]} >= {"Rust"} and any(g["required"] for g in p["gaps"])
    assert all(g["impact_basis"] == "attested_projection" and g["impact"] is not None and g["projected_after"] is not None for g in p["gaps"])
    safe = studio.optimise(db, ADMIN, b["id"], [])
    assert safe["after"] >= safe["before"] and safe["confirmed"] == []
    text = rr.render_text(safe["build"]["layout"], "jake")
    assert "Migrated SQL databases" in text and "Rust" not in text and "AWS" not in text
    full = studio.optimise(db, ADMIN, b["id"], [g["display"] for g in safe["gaps"]])
    assert abs(p["projected"] - safe["after"]) <= 0.5
    assert abs(p["with_gaps"] - full["after"]) <= 0.5
    assert full["after"] >= 95 and full["target_met"] and full["gaps"] == []
    assert not [s for s in full["build"]["suggestions"] if s["applicable"] and s["patch"] and s["kind"] != "expand"]
    rows = db.query("SELECT f.subject, f.status, e.source FROM candidate_facts f JOIN fact_evidence e ON e.fact_id = f.id "
                    "WHERE f.kind = 'skill' AND e.source = 'resume-studio-confirmation'")
    assert {r["status"] for r in rows} == {"verified"} and "Rust" in {r["subject"] for r in rows}


def test_optimise_needs_pro_and_attestation(client):
    d = client.app.state.db
    job = seed(d)
    bid = client.post("/api/studio/build", json={"job_id": job["id"], "template": "jake"}).json()["id"]
    assert client.get(f"/api/studio/builds/{bid}/optimize").json()["target"] == 95
    assert client.post(f"/api/studio/builds/{bid}/optimize", json={"confirm_skills": ["Rust"]}).status_code == 400
    r = client.post(f"/api/studio/builds/{bid}/optimize", json={"confirm_skills": ["Rust", "AWS"], "attest": True})
    assert r.status_code == 200, r.text
    assert r.json()["after"] >= 90
    client.put("/api/studio/plan", json={"username": "admin", "plan": "free"})
    assert client.post(f"/api/studio/builds/{bid}/optimize", json={"confirm_skills": []}).status_code == 402


def _second_user(client):
    from fastapi.testclient import TestClient
    from test_core import PW
    d = client.app.state.db
    from careeros.security import Auth
    Auth(d).create_user("bob", PW, "operator")
    other = TestClient(client.app, base_url="http://testserver")
    r = other.post("/api/login", json={"username": "bob", "password": PW})
    assert r.status_code == 200, r.text
    other.headers["X-CSRF-Token"] = r.json()["csrf"]
    return other, r.json()["user"]["id"]


def test_other_user_cannot_see_or_touch_a_build(client):
    job = seed(client.app.state.db)
    bid = client.post("/api/studio/build", json={"job_id": job["id"], "template": "jake"}).json()["id"]
    other, _ = _second_user(client)
    assert other.get("/api/studio/builds").json() == []
    base = f"/api/studio/builds/{bid}"
    for path in ("", "/file/pdf", "/file/txt", "/bundle", "/versions", "/optimize", "/recruiter"):
        assert other.get(base + path).status_code == 404, path
    assert other.post(base + "/apply", json={"suggestion_ids": ["x"]}).status_code == 404
    assert other.post(base + "/optimize", json={"confirm_skills": []}).status_code in (402, 404)  # plan gate may answer first
    assert other.post(base + "/duplicate", json={}).status_code == 404
    assert other.delete(base).status_code == 404
    assert client.get(base).status_code == 200


def test_other_user_confirm_skills_and_bulk_are_isolated(client):
    d = client.app.state.db
    job = seed(d)
    other, uid = _second_user(client)
    rust = d.one("SELECT id FROM candidate_facts WHERE subject='Rust'")["id"]
    with tenancy.as_owner(uid):
        out = studio.confirm_skills(d, {"username": "bob"}, ["Rust"], job["id"])
        assert out[0]["was"] is None and out[0]["id"] != rust
        assert studio.list_builds(d) == []
        assert d.one("SELECT 1 x FROM job_scores WHERE job_id=?", (job["id"],)) is None
    assert d.one("SELECT status FROM candidate_facts WHERE id=?", (rust,))["status"] == "proposed"
