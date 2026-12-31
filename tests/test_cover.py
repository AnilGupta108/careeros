from careeros.cover import build_cover_letter, render_cover_letter, validate_cover_letter
from careeros.profile import import_resume

from test_core import add_job, client, db  # noqa: F401
from test_magic import RESUME

PROJECT_RESUME = RESUME + """
Projects
Latency Tracer | Python, PostgreSQL Jun 2025
- Built a query latency tracer for PostgreSQL in Python.
"""


def _verified(db):
    import_resume(db, PROJECT_RESUME, "resume.txt", "t")
    db.execute("UPDATE candidate_facts SET status='verified' WHERE owner_id=current_owner()")


def test_cover_letter_quotes_only_verified_facts(db):
    _verified(db)
    job = add_job(db, description="Python and PostgreSQL engineer. Kubernetes a plus. Rust is nice to have.")
    content = build_cover_letter(db, job)
    check = validate_cover_letter(db, content)
    assert check["valid"], check["problems"]
    text = render_cover_letter(content)
    assert "Python Engineer role at Acme" in text and "40%" in text and "Latency Tracer" in text
    assert "rust" not in text.lower()  # in the posting, but not a verified skill
    assert "2019" not in content["paragraphs"][0]["text"]  # dates stripped from the role phrase
    assert text.rstrip().endswith("Jane Doe")


def test_cover_letter_detects_tampering_and_unverified_facts(db):
    _verified(db)
    job = add_job(db, description="Python and PostgreSQL")
    content = build_cover_letter(db, job)
    content["paragraphs"][0]["text"] = content["paragraphs"][0]["text"].replace("40%", "90%")
    assert {p["code"] for p in validate_cover_letter(db, content)["problems"]} == {"ungrounded_number"}
    db.execute("UPDATE candidate_facts SET status='proposed' WHERE owner_id=current_owner()")
    empty = build_cover_letter(db, job)
    assert not validate_cover_letter(db, empty)["valid"]  # no verified facts: no claims, not valid


def test_prepared_pack_includes_validated_cover_letter(client):
    client.post("/api/profile/import", json={"text": PROJECT_RESUME, "source": "t"})
    ids = [f["id"] for f in client.get("/api/facts").json()]
    client.post("/api/facts/bulk-verify", json={"ids": ids})
    job = add_job(client.app.state.db, "cl1", description="Python and PostgreSQL engineer")
    out = client.post(f"/api/jobs/{job['id']}/prepare").json()
    pack = client.get(f"/api/applications/{out['application_id']}/pack").json()
    assert pack["cover_letter_id"] and "Python Engineer role" in pack["cover_letter_text"]
    doc = client.get(f"/api/cover-letters/{pack['cover_letter_id']}/docx")
    assert doc.status_code == 200 and doc.content[:2] == b"PK"
    role = next(f["id"] for f in client.get("/api/facts").json() if f["kind"] == "experience")
    client.post(f"/api/facts/{role}/status", json={"status": "rejected"})
    assert client.get(f"/api/cover-letters/{pack['cover_letter_id']}/docx").status_code == 409
    assert client.get(f"/api/applications/{out['application_id']}/pack").json()["cover_letter_text"] == ""
