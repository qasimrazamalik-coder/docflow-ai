"""File validation, text extraction and chunking."""

import io
import re
import zipfile
from dataclasses import dataclass

from docx import Document as DocxDocument
from pypdf import PdfReader

ALLOWED_TYPES = {"pdf", "docx", "txt"}


class IngestionError(ValueError):
    """Raised for files that cannot be accepted or read."""


@dataclass
class Page:
    number: int | None
    text: str


@dataclass
class ExtractedText:
    pages: list[Page]

    @property
    def full_text(self) -> str:
        return "\n\n".join(page.text for page in self.pages if page.text)

    @property
    def char_count(self) -> int:
        return sum(len(page.text) for page in self.pages)


@dataclass
class Chunk:
    idx: int
    page: int | None
    text: str


def safe_filename(name: str) -> str:
    base = name.replace("\\", "/").split("/")[-1]
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return base[:180] or "document"


def detect_type(filename: str, data: bytes) -> str:
    """Check the extension and the file's real content, so a renamed file is rejected."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_TYPES:
        raise IngestionError("Only PDF, DOCX and TXT files are supported.")
    if not data:
        raise IngestionError("The file is empty.")
    if ext == "pdf" and not data.startswith(b"%PDF"):
        raise IngestionError("The file does not look like a valid PDF.")
    if ext == "docx":
        if not data.startswith(b"PK"):
            raise IngestionError("The file does not look like a valid DOCX.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if "word/document.xml" not in archive.namelist():
                    raise IngestionError("The file does not look like a valid DOCX.")
        except zipfile.BadZipFile as exc:
            raise IngestionError("The file does not look like a valid DOCX.") from exc
    if ext == "txt":
        if b"\x00" in data[:4096]:
            raise IngestionError("The TXT file appears to be binary.")
    return ext


def clean_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(file_type: str, data: bytes) -> ExtractedText:
    try:
        if file_type == "pdf":
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise IngestionError("Password-protected PDFs are not supported.")
            pages = [Page(number=i + 1, text=clean_text(p.extract_text() or "")) for i, p in enumerate(reader.pages)]
        elif file_type == "docx":
            doc = DocxDocument(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            pages = [Page(number=None, text=clean_text("\n".join(parts)))]
        elif file_type == "txt":
            pages = [Page(number=None, text=clean_text(data.decode("utf-8", errors="replace")))]
        else:
            raise IngestionError(f"Unsupported file type: {file_type}")
    except IngestionError:
        raise
    except Exception as exc:  # parser libraries raise many exception types
        raise IngestionError(f"Could not read the file: {exc.__class__.__name__}") from exc

    extracted = ExtractedText(pages=[p for p in pages if p.text])
    if extracted.char_count < 20:
        raise IngestionError("No readable text was found. Scanned PDFs need OCR, which is on the roadmap.")
    return extracted


def chunk_pages(pages: list[Page], chunk_size: int, overlap: int) -> list[Chunk]:
    """Split each page into overlapping windows that end on sentence boundaries where possible."""
    result: list[Chunk] = []
    for page in pages:
        text = page.text
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            if end < len(text):
                window = text[start:end]
                boundary = max(window.rfind("\n"), window.rfind(". "), window.rfind("? "), window.rfind("! "))
                if boundary > chunk_size * 0.5:
                    end = start + boundary + 1
            piece = text[start:end].strip()
            if piece:
                result.append(Chunk(idx=len(result), page=page.number, text=piece))
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return result
