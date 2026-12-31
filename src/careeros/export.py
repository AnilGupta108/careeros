from __future__ import annotations

import io
import json

from docx import Document
from docx.shared import Pt

from .db import Database
from .matching import display


def resume_docx(db: Database, content: dict) -> bytes:
    """Single-column, plain-style DOCX (no tables or text boxes) for ATS-friendly parsing."""
    facts = {f["id"]: f for f in db.query("SELECT id, subject FROM candidate_facts WHERE owner_id=current_owner()")}
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    doc.add_heading(content.get("headline") or "Resume", level=0)
    summary = (content.get("summary") or {}).get("text")
    if summary:
        doc.add_paragraph(summary)
    skills = [display(facts[i]["subject"]) for i in content.get("skills", []) if i in facts]
    if skills:
        doc.add_heading("Skills", level=1)
        doc.add_paragraph(", ".join(skills))
    for section in content.get("sections", []):
        doc.add_heading(section.get("title", ""), level=1)
        for bullet in section.get("bullets", []):
            doc.add_paragraph(bullet.get("text", ""), style="List Bullet")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
