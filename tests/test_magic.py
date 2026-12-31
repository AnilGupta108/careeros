from careeros import tenancy
from careeros.autopilot import autopilot, prepare, tailor
from careeros.profile import extract, import_resume
from careeros.resume import validate_resume

from test_core import add_job, client, db  # noqa: F401  (fixtures and helpers)

RESUME = """Jane Doe
jane@example.com

Senior Engineer, Acme Corp 2019 - Present
- Cut API latency 40% using Python and PostgreSQL
- Led migration to Kubernetes

B.Sc. Computer Science, State University
Skills: Python, SQL, Docker
"""


def test_extract_is_evidence_backed_and_boundary_safe():
    out = extract(RESUME + "\nI built JavaScript apps.")
    kinds = {(p["kind"], p["subject"]) for p in out["proposals"]}
    assert ("skill", "python") in kinds and ("skill", "javascript") in kinds
    assert ("skill", "java") not in kinds  # "JavaScript" must not imply Java
    assert ("contact", "Name: Jane Doe") in kinds
    assert out["suggested_name"] == "Jane Doe"
    assert all(p["quote"] for p in out["proposals"])
    exp = next(p for p in out["proposals"] if p["kind"] == "experience")
    assert exp["start_date"] == "2019" and exp["end_date"] is None and "40%" in exp["body"]


def test_extract_month_precision_education_and_contact_header(db):
    resume = """mail id: candidate@example.com
Candidate Person
+91 7000000000 | linkedin.com/in/candidate | github.com/candidate
Professional Summary
Software Engineer with Python and FastAPI experience.
Work Experience
Example Systems Jul 2025 – Present
- Built reliable services with Python.
Projects
Project Alpha | Python, FastAPI Jun 2025
- Built a local search tool.
Project Beta | C++, Linux Apr 2024
- Added safe command execution.
Education
Sample Institute Nov 2021 – Jun 2025
Bachelor of Technology in Computer Engineering
"""
    out = extract(resume)
    proposals = out["proposals"]
    experience = next(p for p in proposals if p["kind"] == "experience")
    education = next(p for p in proposals if p["kind"] == "education")
    projects = [p for p in proposals if p["kind"] == "project"]
    contacts = {p["subject"] for p in proposals if p["kind"] == "contact"}
    assert experience["start_date"] == "Jul 2025" and experience["end_date"] is None
    assert education["subject"].startswith("Sample Institute")
    assert education["start_date"] == "Nov 2021" and education["end_date"] == "Jun 2025"
    assert "Bachelor of Technology" in education["body"]
    assert [(p["subject"], p["start_date"]) for p in projects] == [
        ("Project Alpha", "Jun 2025"), ("Project Beta", "Apr 2024"),
    ]
    assert "Technologies: Python, FastAPI" in projects[0]["body"]
    assert "local search tool" in projects[0]["body"]
    assert out["suggested_name"] == "Candidate Person"
    assert {
        "Email: candidate@example.com",
        "Name: Candidate Person",
        "Phone: +91 7000000000",
        "LinkedIn: linkedin.com/in/candidate",
        "GitHub: github.com/candidate",
    }.issubset(contacts)
    assert all(p["quote"] for p in proposals)
    import_resume(db, resume, "resume.txt", "test")
    project_fact = db.one("SELECT id, status FROM candidate_facts WHERE kind='project' AND subject='Project Alpha'")
    assert project_fact["status"] == "proposed"
    assert db.one("SELECT quote FROM fact_evidence WHERE fact_id=?", (project_fact["id"],))["quote"].startswith("Project Alpha")


def verify_all(db):
    db.execute("UPDATE candidate_facts SET status='verified' WHERE owner_id=current_owner()")


def test_import_is_idempotent_and_proposed_only(db):
    first = import_resume(db, RESUME, "resume.txt", "t")
    assert first["added"] > 5 and db.one("SELECT COUNT(*) n FROM candidate_facts WHERE status='verified'")["n"] == 0
    assert import_resume(db, RESUME, "resume.txt", "t")["added"] == 0


def test_resume_headline_requires_verified_evidence(db):
    import_resume(db, RESUME, "resume.txt", "t")
    name = db.one("SELECT id FROM candidate_facts WHERE kind='contact' AND subject='Name: Jane Doe'")["id"]
    content = {"headline": "Jane Doe", "headline_fact_ids": [name]}
    assert not validate_resume(db, content)["valid"]
    db.execute("UPDATE candidate_facts SET status='verified' WHERE owner_id=current_owner() AND id=?", (name,))
    assert validate_resume(db, content)["valid"]


def test_tailored_resume_always_validates_and_prepare_reaches_approval(db):
    import_resume(db, RESUME, "resume.txt", "t")
    verify_all(db)
    job = add_job(db, description="We need Python and Kubernetes experience. Rust is a plus.")
    content = tailor(db, job)
    assert validate_resume(db, content)["valid"]
    assert "rust" not in str(content).lower()  # never claims a skill the candidate lacks
    result = prepare(db, job["id"])
    assert result["valid"] and "rust" in result["coverage"]["missing"]
    assert db.one("SELECT state FROM applications")["state"] == "AWAITING_APPROVAL"


def test_autopilot_prepares_but_never_approves(db, monkeypatch):
    monkeypatch.setattr("careeros.autopilot.discover_enabled", lambda _db: {})
    import_resume(db, RESUME, "resume.txt", "t")
    verify_all(db)
    add_job(db, "7", title="Python Engineer", description="Python, SQL, Docker")
    tenancy.put_setting(db, "matching.prefs", {"target_titles": ["python engineer"]}, "t")
    tenancy.put_setting(db, "autopilot.config", {"min_score": 50}, "t")
    result = autopilot(db, {})
    assert result["prepared"], result
    assert {a["state"] for a in db.query("SELECT state FROM applications")} == {"AWAITING_APPROVAL"}


def test_prepare_requires_verified_skills(client):
    r = client.post("/api/jobs/1/prepare")
    assert r.status_code == 400


def test_synthetic_profile_end_to_end_truthful_export(client):
    client.post("/api/profile/import", json={"text": RESUME, "source": "synthetic.txt"})
    facts = {f["subject"]: f["id"] for f in client.get("/api/facts").json()}
    assert client.post("/api/facts/bulk-verify", json={"ids": list(facts.values())}).json()["verified"] == len(facts)
    role = facts["Senior Engineer, Acme Corp 2019 - Present"]
    truthful = {"headline": "Resume", "skills": [facts["python"]],
                "sections": [{"title": "Experience", "bullets": [{"text": "Cut API latency 40% using Python", "fact_ids": [role]}]}]}
    fabricated = {"sections": [{"title": "Experience", "bullets": [{"text": "Cut API latency 95% using Python", "fact_ids": [role]}]}]}

    good = client.post("/api/resumes", json={"title": "truthful", "content": truthful}).json()
    bad = client.post("/api/resumes", json={"title": "fabricated", "content": fabricated}).json()
    assert good["valid"] and not bad["valid"]
    docx = client.get(f"/api/resumes/{good['id']}/docx")
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    assert client.get(f"/api/resumes/{bad['id']}/docx").status_code == 409

    # A fact rejected after saving must block export of documents that cite it.
    assert client.post(f"/api/facts/{role}/status", json={"status": "rejected"}).status_code == 200
    assert client.get(f"/api/resumes/{good['id']}/docx").status_code == 409


def _docx_bytes(text):
    import io
    from docx import Document
    doc = Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pdf_bytes(lines):
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    ops = ["BT", "/F1 11 Tf", "14 TL", "50 780 Td"] + [f"({esc(l)}) Tj T*" for l in lines] + ["ET"]
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def test_resume_file_upload_docx_and_pdf(client):
    docx = client.post("/api/profile/import-file?name=resume.docx", content=_docx_bytes(RESUME),
                       headers={"Content-Type": "application/octet-stream"})
    assert docx.status_code == 200 and docx.json()["added"] > 5
    facts = client.get("/api/facts").json()
    assert all(f["status"] == "proposed" for f in facts)
    assert ("skill", "python") in {(f["kind"], f["subject"]) for f in facts}

    pdf_resume = ["Sam Rivera", "sam@example.org", "Data Engineer, Beta Labs 2020 - Present",
                  "- Built Rust pipelines", "Skills: Rust, Terraform"]
    pdf = client.post("/api/profile/import-file?name=cv.pdf", content=_pdf_bytes(pdf_resume),
                      headers={"Content-Type": "application/octet-stream"})
    assert pdf.status_code == 200, pdf.text
    subjects = {f["subject"] for f in client.get("/api/facts").json()}
    assert "Email: sam@example.org" in subjects and "rust" in subjects
    db = client.app.state.db
    assert db.one("SELECT source FROM fact_evidence WHERE source LIKE '%cv.pdf'")["source"] == "uploaded file: cv.pdf"


def test_resume_file_upload_rejects_unsafe_input(client):
    import io
    import zipfile
    from careeros.documents import MAX_UPLOAD_BYTES
    post = lambda data, name="x": client.post(f"/api/profile/import-file?name={name}", content=data,
                                              headers={"Content-Type": "application/octet-stream"})
    assert post(b"MZ\x90\x00 not a resume").status_code == 400
    assert post(b"").status_code == 400
    assert post(b"%PDF-" + b"0" * MAX_UPLOAD_BYTES).status_code == 413
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("readme.txt", "plain zip, not a Word document")
    assert "not a Word document" in post(buf.getvalue(), "fake.docx").json()["detail"]
    no_csrf = client.__class__(client.app, base_url="http://testserver", cookies=client.cookies)
    assert no_csrf.post("/api/profile/import-file", content=_docx_bytes(RESUME)).status_code == 403


def test_docx_and_pack_endpoints(client):
    client.post("/api/profile/import", json={"text": RESUME, "source": "t"})
    ids = [f["id"] for f in client.get("/api/facts").json()]
    assert client.post("/api/facts/bulk-verify", json={"ids": ids}).json()["verified"] == len(ids)
    sid = client.post("/api/sources", json={"provider": "lever", "tenant": "acme"}).json()["id"]
    from careeros.discovery.ingest import upsert_jobs
    from test_core import add_job as _  # noqa: F401
    db = client.app.state.db
    source = db.one("SELECT * FROM job_sources WHERE id=?", (sid,))
    job = {"provider": "lever", "tenant": "acme", "external_id": "x", "title": "Python Dev", "company": "A", "location": "Remote",
           "remote": True, "employment_type": None, "department": None, "salary_min": None, "salary_max": None,
           "salary_currency": None, "url": "u", "apply_url": "a", "description": "Python", "posted_at": None,
           "source_updated_at": None, "content_hash": "h", "injection_flags": []}
    upsert_jobs(db, source, [job], True)
    jid = db.one("SELECT id FROM jobs")["id"]
    out = client.post(f"/api/jobs/{jid}/prepare").json()
    assert out["valid"]
    doc = client.get(f"/api/resumes/{out['resume_id']}/docx")
    assert doc.status_code == 200 and doc.content[:2] == b"PK"
    pack = client.get(f"/api/applications/{out['application_id']}/pack").json()
    assert "Jane Doe" in pack["resume_text"] and "Email: jane@example.com" in pack["contacts"]
    assert pack["resume_valid"]
    for fact in client.get("/api/facts").json():
        if fact["kind"] == "skill":
            client.post(f"/api/facts/{fact['id']}/status", json={"status": "rejected"})
    stale = client.get(f"/api/applications/{out['application_id']}/pack").json()
    assert not stale["resume_valid"] and stale["resume_text"] == ""
    assert client.post(f"/api/applications/{out['application_id']}/mark-submitted", json={}).status_code == 400  # not approved yet
    assert client.get("/api/insights").status_code == 200
