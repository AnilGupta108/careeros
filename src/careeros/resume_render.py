"""One resolved layout model rendered to PDF (reportlab), DOCX (python-docx) and plain text.

Every template is single-column with real, selectable text and standard section headings so applicant-tracking
systems can parse it. Template looks are original reimplementations; no third-party template source is copied.
"""
from __future__ import annotations

import io
import re
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer
from reportlab.platypus.flowables import HRFlowable

from .db import Database
from .matching import display
from .profile import DATE_RANGE

TIERS = ("free", "pro", "premium")

TEMPLATES: dict[str, dict] = {
    "jake": {
        "name": "Jake's Resume", "tier": "free",
        "description": "The engineer favourite: centred name, pipe-separated contacts, ruled small-caps headings, dates flush right.",
        "inspiration": "Layout idea from Jake Gutierrez's resume template on Overleaf (MIT). Reimplemented; no source copied.",
        "font": "Times", "body": 10.5, "name_size": 24, "align": "center", "heading": "rule", "accent": "#111111",
        "margin": 0.55, "lead": 1.22, "skills_pos": "bottom", "skills_label": "Technical Skills", "sep": "  |  ", "gap": 5},
    "classic": {
        "name": "Classic", "tier": "free",
        "description": "Conservative serif layout for any industry. Summary first, bold uppercase headings.",
        "inspiration": "Traditional chronological resume conventions.",
        "font": "Times", "body": 11, "name_size": 20, "align": "center", "heading": "plain", "accent": "#111111",
        "margin": 0.75, "lead": 1.25, "skills_pos": "top", "skills_label": "Skills", "sep": "  ·  ", "gap": 7},
    "modern": {
        "name": "Modern", "tier": "pro",
        "description": "Clean sans-serif with a cobalt accent on headings. Left-aligned header, airy spacing.",
        "inspiration": "Contemporary product-company resumes.",
        "font": "Helvetica", "body": 10, "name_size": 22, "align": "left", "heading": "accent", "accent": "#2747c7",
        "margin": 0.65, "lead": 1.3, "skills_pos": "top", "skills_label": "Skills", "sep": "   ·   ", "gap": 7},
    "compact": {
        "name": "Compact", "tier": "pro",
        "description": "Dense one-page fitter: tighter margins and type, ideal when you are just over one page.",
        "inspiration": "One-page technical resume conventions.",
        "font": "Helvetica", "body": 9.3, "name_size": 17, "align": "center", "heading": "rule", "accent": "#222222",
        "margin": 0.45, "lead": 1.16, "skills_pos": "top", "skills_label": "Skills", "sep": " | ", "gap": 3},
    "mono": {
        "name": "Mono Engineer", "tier": "premium",
        "description": "Single-column take on the Deedy look with a monospace header. Two-column layouts are avoided on purpose.",
        "inspiration": "Inspired by the Deedy resume (Apache-2.0) look; kept single-column for ATS safety. Reimplemented.",
        "font": "Helvetica", "head_font": "Courier", "body": 9.8, "name_size": 21, "align": "left", "heading": "accent",
        "accent": "#0f766e", "margin": 0.6, "lead": 1.24, "skills_pos": "top", "skills_label": "Stack", "sep": "  /  ", "gap": 6},
    "executive": {
        "name": "Executive", "tier": "premium",
        "description": "Summary-led serif layout with generous spacing for senior and leadership roles.",
        "inspiration": "Executive resume conventions.",
        "font": "Times", "body": 11, "name_size": 23, "align": "center", "heading": "rule", "accent": "#1e293b",
        "margin": 0.8, "lead": 1.3, "skills_pos": "top", "skills_label": "Core Competencies", "sep": "   |   ", "gap": 8},
}

PDF_FONTS = {"Times": ("Times-Roman", "Times-Bold", "Times-Italic"),
             "Helvetica": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique"),
             "Courier": ("Courier", "Courier-Bold", "Courier-Oblique")}
DOCX_FONTS = {"Times": "Times New Roman", "Helvetica": "Arial", "Courier": "Courier New"}
HEADINGS = {"experience": "Experience", "project": "Projects", "education": "Education"}
CONTACT_ORDER = ("email", "phone", "linkedin", "github")

SAMPLE_CONTENT_LAYOUT = {
    "name": "Alex Example", "contacts": ["alex@example.com", "+91 90000 00000", "linkedin.com/in/alex-example", "github.com/alex-example"],
    "summary": "Sample text for template preview only. Backend engineer focused on Python services and data pipelines.",
    "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Kubernetes", "Amazon Web Services"],
    "blocks": [
        {"heading": "Experience", "entries": [
            {"title": "Software Engineer", "org": "Example Corp", "dates": "Jan 2022 – Present", "meta": "",
             "bullets": ["Built REST APIs in Python and FastAPI serving internal teams.",
                         "Moved batch jobs to containerised workers on Kubernetes."]},
            {"title": "Engineering Intern", "org": "Sample Labs", "dates": "Jun 2021 – Dec 2021", "meta": "",
             "bullets": ["Wrote PostgreSQL migrations and test fixtures."]}]},
        {"heading": "Projects", "entries": [
            {"title": "Job tracker", "org": "", "dates": "2023", "meta": "Python, React",
             "bullets": ["Personal project that tracks applications end to end."]}]},
        {"heading": "Education", "entries": [
            {"title": "B.Tech, Computer Science", "org": "Sample University", "dates": "2018 – 2022", "meta": "", "bullets": []}]},
    ],
}


def template(tid: str | None) -> dict:
    return TEMPLATES.get(tid or "", TEMPLATES["jake"])


def template_list() -> list[dict]:
    keys = ("name", "tier", "description", "inspiration", "font", "align", "heading", "accent", "skills_pos", "skills_label", "sep")
    return [{"id": tid, "ats_safe": True, **{k: t[k] for k in keys}} for tid, t in TEMPLATES.items()]


# ---------- layout model ----------
def split_header(subject: str, start: str | None = None, end: str | None = None) -> tuple[str, str, str]:
    """Split a fact subject such as 'Engineer, Acme  Jan 2020 – Present' into title, organisation and dates (verbatim)."""
    subject = re.sub(r"\s+", " ", subject or "").strip()
    m = DATE_RANGE.search(subject)
    if m:
        dates = m.group(0)
        head = (subject[:m.start()] + " " + subject[m.end():]).strip()
        head = re.sub(r"[(\[]\s*[)\]]", "", head)
    else:
        dates = f"{start} – {end}" if start and end else (start or "")
        head = subject
    head = re.sub(r"[\s|,–—-]+$", "", head).strip(" |,")
    title, org = head, ""
    for sep in (" | ", " at ", " @ ", ", ", " — ", " – ", " - "):
        if sep in head:
            a, b = head.split(sep, 1)
            if a.strip() and b.strip():
                title, org = a.strip(), b.strip(" |,")
                break
    return title, org, dates


def contact_value(subject: str) -> tuple[str, str]:
    label, _, value = (subject or "").partition(":")
    if not value:
        return "other", subject.strip()
    return label.strip().lower(), value.strip()


def _legacy_kind(title: str) -> str:
    t = (title or "").strip().lower()
    if t == "projects":
        return "list"
    if t.startswith("education"):
        return "list"
    return "experience"


def build_layout(db: Database, content: dict) -> dict:
    """Resolve stored resume content (fact ids) into display strings, grouped into headed blocks."""
    facts = {f["id"]: f for f in db.query("SELECT id, kind, subject FROM candidate_facts WHERE owner_id=current_owner()")}
    headline = content.get("headline") or ""
    contacts = []
    for fid in content.get("contact_ids", []):
        if fid in facts:
            kind, value = contact_value(facts[fid]["subject"])
            if kind != "name" and value:
                contacts.append(value)
    skills = [display(facts[i]["subject"]) for i in content.get("skills", []) if i in facts]
    blocks: list[dict] = []
    for idx, sec in enumerate(content.get("sections", [])):
        kind = sec.get("kind") or _legacy_kind(sec.get("title", ""))
        bullets = [b.get("text", "") for b in sec.get("bullets", []) if b.get("text", "").strip()]
        if kind == "list" or kind == "other":
            heading, entry = sec.get("title") or "Additional", {"title": "", "org": "", "dates": "", "meta": "", "bullets": bullets, "src": idx}
        else:
            heading = HEADINGS.get(kind, "Experience")
            if "org" in sec or "dates" in sec:
                title, org, dates = sec.get("title", ""), sec.get("org", ""), sec.get("dates", "")
            else:
                title, org, dates = split_header(sec.get("title", ""))
            entry = {"title": title, "org": org, "dates": dates, "meta": sec.get("meta", ""), "bullets": bullets, "src": idx}
        if blocks and blocks[-1]["heading"] == heading:
            blocks[-1]["entries"].append(entry)
        else:
            blocks.append({"heading": heading, "entries": [entry]})
    return {"name": "" if headline.casefold() == "resume" else headline, "contacts": contacts,
            "summary": (content.get("summary") or {}).get("text", ""), "skills": skills, "blocks": blocks}


def ordered_sections(layout: dict, tpl: dict) -> list[tuple[str, object]]:
    parts: list[tuple[str, object]] = []
    if layout.get("summary"):
        parts.append(("summary", layout["summary"]))
    if layout.get("skills") and tpl["skills_pos"] == "top":
        parts.append(("skills", layout["skills"]))
    for block in layout.get("blocks", []):
        parts.append(("block", block))
    if layout.get("skills") and tpl["skills_pos"] != "top":
        parts.append(("skills", layout["skills"]))
    return parts


# ---------- plain text ----------
def render_text(layout: dict, tid: str | None = None) -> str:
    tpl = template(tid)
    lines = [layout.get("name") or "Resume"]
    if layout.get("contacts"):
        lines.append(" | ".join(layout["contacts"]))
    for kind, value in ordered_sections(layout, tpl):
        if kind == "summary":
            lines += ["", "SUMMARY", value]
        elif kind == "skills":
            lines += ["", tpl["skills_label"].upper(), ", ".join(value)]
        else:
            lines += ["", value["heading"].upper()]
            for e in value["entries"]:
                head = " — ".join(x for x in (e["title"], e["org"]) if x)
                if head or e["dates"]:
                    lines.append(f"{head}    {e['dates']}".strip())
                if e.get("meta"):
                    lines.append(e["meta"])
                lines += ["- " + b for b in e["bullets"]]
    return "\n".join(lines).strip() + "\n"


# ---------- PDF ----------
def _t(text: str) -> str:
    """Standard PDF fonts cover Windows-1252 only; anything else becomes '?' instead of an invisible glyph."""
    text = str(text or "").replace("\u2011", "-").replace("\u00a0", " ")
    return escape(text.encode("cp1252", "replace").decode("cp1252"))


class _Row(Flowable):
    """Left paragraph with a right-aligned string on the first line (dates). Drawn left-then-right so extracted
    text keeps reading order."""

    def __init__(self, left: Paragraph, right: str, font: str, size: float, color):
        super().__init__()
        self.left, self.right, self.font, self.size, self.color = left, right, font, size, color

    def wrap(self, avail_w, avail_h):
        self.rw = stringWidth(self.right, self.font, self.size) + (10 if self.right else 0)
        _, lh = self.left.wrap(avail_w - self.rw, avail_h)
        self.aw, self.h = avail_w, max(lh, self.size * 1.25)
        return avail_w, self.h

    def draw(self):
        self.left.drawOn(self.canv, 0, self.h - self.left.height)
        if self.right:
            self.canv.setFont(self.font, self.size)
            self.canv.setFillColor(self.color)
            self.canv.drawRightString(self.aw, self.h - self.size, self.right)


class _Bullet(Flowable):
    """Paragraph with a vector dot instead of a bullet glyph: standard-font bullets extract as junk (\\x7f) in parsers."""

    def __init__(self, para: Paragraph, size: float, color):
        super().__init__()
        self.para, self.size, self.color = para, size, color

    def wrap(self, avail_w, avail_h):
        _, self.h = self.para.wrap(avail_w, avail_h)
        return avail_w, self.h

    def split(self, avail_w, avail_h):
        return []

    def draw(self):
        self.para.drawOn(self.canv, 0, 0)
        self.canv.setFillColor(self.color)
        first_baseline = self.h - self.para.style.leading + (self.para.style.leading - self.size) / 2
        self.canv.circle(self.para.style.leftIndent / 2 + 0.5, first_baseline + self.size * 0.3, self.size * 0.14, stroke=0, fill=1)


def render_pdf(layout: dict, tid: str | None = None, title: str = "") -> bytes:
    tpl = template(tid)
    regular, bold, italic = PDF_FONTS[tpl["font"]]
    head_regular, head_bold, _ = PDF_FONTS[tpl.get("head_font", tpl["font"])]
    size, lead, accent = tpl["body"], tpl["body"] * tpl["lead"], HexColor(tpl["accent"])
    ink, muted = HexColor("#111111"), HexColor("#444444")
    align = TA_CENTER if tpl["align"] == "center" else TA_LEFT
    st = {
        "name": ParagraphStyle("name", fontName=head_bold, fontSize=tpl["name_size"], leading=tpl["name_size"] * 1.15,
                               alignment=align, textColor=accent if tpl["heading"] == "accent" else ink, spaceAfter=8),
        "contact": ParagraphStyle("contact", fontName=regular, fontSize=size - 0.5, leading=lead, alignment=align, textColor=muted),
        "heading": ParagraphStyle("heading", fontName=head_bold, fontSize=size + 1.2, leading=(size + 1.2) * 1.2,
                                  textColor=accent if tpl["heading"] == "accent" else ink, spaceBefore=tpl["gap"], spaceAfter=1),
        "body": ParagraphStyle("body", fontName=regular, fontSize=size, leading=lead, textColor=ink),
        "entry": ParagraphStyle("entry", fontName=regular, fontSize=size, leading=lead, textColor=ink, spaceBefore=2),
        "meta": ParagraphStyle("meta", fontName=italic, fontSize=size - 0.6, leading=lead * 0.95, textColor=muted),
        "bullet": ParagraphStyle("bullet", fontName=regular, fontSize=size, leading=lead, textColor=ink, leftIndent=11,
                                 bulletIndent=2, bulletFontName=regular, bulletFontSize=size),
    }
    story: list = []
    story.append(Paragraph(_t(layout.get("name") or "Resume"), st["name"]))
    if layout.get("contacts"):
        story.append(Paragraph(_t(tpl["sep"]).join(_t(c) for c in layout["contacts"]), st["contact"]))

    def heading(text: str) -> None:
        story.append(Paragraph(_t(text.upper()), st["heading"]))
        if tpl["heading"] in ("rule", "accent"):
            story.append(HRFlowable(width="100%", thickness=0.7 if tpl["heading"] == "rule" else 0.5,
                                    color=accent if tpl["heading"] == "rule" else HexColor("#cbd5e1"), spaceBefore=1, spaceAfter=3))

    for kind, value in ordered_sections(layout, tpl):
        if kind == "summary":
            heading("Summary")
            story.append(Paragraph(_t(value), st["body"]))
        elif kind == "skills":
            heading(tpl["skills_label"])
            story.append(Paragraph(f"<font name='{bold}'>Skills:</font> " + ", ".join(_t(s) for s in value), st["body"]))
        else:
            heading(value["heading"])
            for e in value["entries"]:
                left = f"<font name='{bold}'>{_t(e['title'])}</font>" if e["title"] else ""
                if e["org"]:
                    left += f"<font name='{italic}'>{' — ' if left else ''}{_t(e['org'])}</font>"
                if left or e["dates"]:
                    story.append(_Row(Paragraph(left or "&nbsp;", st["entry"]), e["dates"].encode("cp1252", "replace").decode("cp1252"),
                                      regular, size - 0.3, muted))
                if e.get("meta"):
                    story.append(Paragraph(_t(e["meta"]), st["meta"]))
                for b in e["bullets"]:
                    story.append(_Bullet(Paragraph(_t(b), st["bullet"]), size, ink))
                story.append(Spacer(1, 2))
    buf = io.BytesIO()
    margin = tpl["margin"] * inch
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin * 0.85,
                            bottomMargin=margin * 0.85, title=title or f"{layout.get('name') or 'Resume'} – Resume",
                            author=layout.get("name") or "", creator="CareerOS Resume Studio", subject="Resume")
    doc.build(story)
    return buf.getvalue()


def render_letter_pdf(layout: dict, text: str, tid: str | None = None) -> bytes:
    """Cover letter that shares the resume's header and typography."""
    tpl = template(tid)
    regular, _, _ = PDF_FONTS[tpl["font"]]
    _, head_bold, _ = PDF_FONTS[tpl.get("head_font", tpl["font"])]
    size = tpl["body"] + 0.5
    align = TA_CENTER if tpl["align"] == "center" else TA_LEFT
    story = [Paragraph(_t(layout.get("name") or ""), ParagraphStyle("n", fontName=head_bold, fontSize=tpl["name_size"],
                                                                    leading=tpl["name_size"] * 1.15, alignment=align,
                                                                    textColor=HexColor(tpl["accent"])))]
    if layout.get("contacts"):
        story.append(Paragraph(_t(tpl["sep"]).join(_t(c) for c in layout["contacts"]),
                               ParagraphStyle("c", fontName=regular, fontSize=size - 1, leading=size * 1.3, alignment=align)))
    story.append(HRFlowable(width="100%", thickness=0.6, color=HexColor(tpl["accent"]), spaceBefore=6, spaceAfter=14))
    body = ParagraphStyle("b", fontName=regular, fontSize=size, leading=size * 1.45, spaceAfter=9)
    for block in [b for b in text.split("\n\n") if b.strip()]:
        story.append(Paragraph(_t(block).replace("\n", "<br/>"), body))
    buf = io.BytesIO()
    margin = max(0.75, tpl["margin"]) * inch
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
                      title="Cover letter", author=layout.get("name") or "", creator="CareerOS Resume Studio").build(story)
    return buf.getvalue()


# ---------- DOCX ----------
def _rule(paragraph, color: str) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", color.lstrip("#"))):
        bottom.set(qn(k), v)
    border.append(bottom)
    ppr.append(border)


def render_docx(layout: dict, tid: str | None = None) -> bytes:
    tpl = template(tid)
    font = DOCX_FONTS[tpl["font"]]
    head_font = DOCX_FONTS[tpl.get("head_font", tpl["font"])]
    accent = RGBColor.from_string(tpl["accent"].lstrip("#").upper())
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.27), Inches(11.69)
    sec.left_margin = sec.right_margin = Inches(tpl["margin"])
    sec.top_margin = sec.bottom_margin = Inches(tpl["margin"] * 0.85)
    width = Inches(8.27 - 2 * tpl["margin"])
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = font, Pt(tpl["body"])
    normal.paragraph_format.space_after = Pt(1)
    align = WD_ALIGN_PARAGRAPH.CENTER if tpl["align"] == "center" else WD_ALIGN_PARAGRAPH.LEFT

    p = doc.add_paragraph()
    p.alignment = align
    run = p.add_run(layout.get("name") or "Resume")
    run.bold, run.font.size, run.font.name = True, Pt(tpl["name_size"]), head_font
    if tpl["heading"] == "accent":
        run.font.color.rgb = accent
    if layout.get("contacts"):
        p = doc.add_paragraph(tpl["sep"].join(layout["contacts"]))
        p.alignment = align

    def heading(text: str) -> None:
        hp = doc.add_paragraph()
        hp.paragraph_format.space_before = Pt(tpl["gap"] + 2)
        hp.paragraph_format.space_after = Pt(2)
        r = hp.add_run(text.upper())
        r.bold, r.font.size, r.font.name = True, Pt(tpl["body"] + 1.2), head_font
        if tpl["heading"] == "accent":
            r.font.color.rgb = accent
        if tpl["heading"] in ("rule", "accent"):
            _rule(hp, tpl["accent"] if tpl["heading"] == "rule" else "#CBD5E1")

    for kind, value in ordered_sections(layout, tpl):
        if kind == "summary":
            heading("Summary")
            doc.add_paragraph(value)
        elif kind == "skills":
            heading(tpl["skills_label"])
            sp = doc.add_paragraph()
            sp.add_run("Skills: ").bold = True
            sp.add_run(", ".join(value))
        else:
            heading(value["heading"])
            for e in value["entries"]:
                if e["title"] or e["org"] or e["dates"]:
                    ep = doc.add_paragraph()
                    ep.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
                    if e["title"]:
                        ep.add_run(e["title"]).bold = True
                    if e["org"]:
                        ep.add_run((" — " if e["title"] else "") + e["org"]).italic = True
                    if e["dates"]:
                        ep.add_run("\t" + e["dates"])
                if e.get("meta"):
                    doc.add_paragraph().add_run(e["meta"]).italic = True
                for b in e["bullets"]:
                    doc.add_paragraph(b, style="List Bullet")
    buf = io.BytesIO()
    doc.core_properties.title = f"{layout.get('name') or 'Resume'} – Resume"
    doc.core_properties.author = layout.get("name") or ""
    doc.save(buf)
    return buf.getvalue()


def docx_text(data: bytes) -> str:
    doc = Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs)


def pdf_text(data: bytes) -> tuple[str, int]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages), len(reader.pages)


def safe_filename(person: str, company: str) -> str:
    clean = lambda s: re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")[:48]
    return "_".join(x for x in (clean(person) or "Resume", clean(company)) if x)
