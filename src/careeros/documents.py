from __future__ import annotations

import io
import zipfile

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED_BYTES = 50 * 1024 * 1024
MAX_PDF_PAGES = 20


class DocumentError(ValueError):
    pass


def extract_text(data: bytes, filename: str = "") -> str:
    """Extract plain text from an uploaded resume. The format is decided by content, not the filename."""
    if not data:
        raise DocumentError("the file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError("the file is larger than 5 MB")
    if data.startswith(b"%PDF-"):
        text = _pdf_text(data)
    elif data.startswith(b"PK\x03\x04"):
        text = _docx_text(data)
    else:
        raise DocumentError("unsupported file: upload a PDF or DOCX resume")
    if len(text.strip()) < 40:
        raise DocumentError("no readable text was found; scanned or image-only resumes are not supported")
    return text


def _docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if "word/document.xml" not in names:
                raise DocumentError("the ZIP file is not a Word document")
            if sum(info.file_size for info in archive.infolist()) > MAX_UNZIPPED_BYTES:
                raise DocumentError("the document expands beyond the allowed size")
    except zipfile.BadZipFile as exc:
        raise DocumentError("the Word document is damaged") from exc

    from docx import Document

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentError("the Word document could not be read") from exc
    lines = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells: list[str] = []
            for cell in row.cells:
                if cell.text not in cells:
                    cells.append(cell.text)
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentError("password-protected PDFs are not supported")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentError(f"the PDF has more than {MAX_PDF_PAGES} pages")
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise DocumentError("the PDF could not be read") from exc
