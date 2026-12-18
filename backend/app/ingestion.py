"""File validation, text extraction and chunking."""

import io
import re
import zipfile
from dataclasses import dataclass

from docx import Document as DocxDocument
from pypdf import PdfReader

ALLOWED_TYPES = {"pdf", "docx", "txt", "png", "jpg"}
IMAGE_TYPES = {"png", "jpg"}
_EXTENSION_ALIASES = {"jpeg": "jpg"}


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
    ext = _EXTENSION_ALIASES.get(ext, ext)
    if ext not in ALLOWED_TYPES:
        raise IngestionError("Only PDF, DOCX, TXT, PNG and JPG files are supported.")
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
    if ext == "png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise IngestionError("The file does not look like a valid PNG.")
    if ext == "jpg" and not data.startswith(b"\xff\xd8\xff"):
        raise IngestionError("The file does not look like a valid JPG.")
    return ext


def clean_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[^\S\n]+", " ", text)  # every whitespace but newline, Unicode spaces included
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(file_type: str, data: bytes, require_text: bool = True) -> ExtractedText:
    """Read the text layer. With require_text=False, a file with no readable text (a scan or an image) returns
    empty pages instead of raising, so the caller can try OCR."""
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
        elif file_type in IMAGE_TYPES:
            pages = []
        else:
            raise IngestionError(f"Unsupported file type: {file_type}")
    except IngestionError:
        raise
    except Exception as exc:  # parser libraries raise many exception types
        raise IngestionError(f"Could not read the file: {exc.__class__.__name__}") from exc

    extracted = ExtractedText(pages=[p for p in pages if p.text])
    if require_text and extracted.char_count < 20:
        raise IngestionError(NO_TEXT_MESSAGE)
    return extracted


NO_TEXT_MESSAGE = (
    "No readable text was found. Scanned PDFs and images are read with OCR, which needs a hosted AI provider with a "
    "vision model (an admin can choose one under Settings)."
)
_MAX_IMAGE_SIDE = 1600


def _normalise_image(data: bytes) -> bytes | None:
    """Downscale to a size vision models accept and re-encode as JPEG. Returns None for unreadable images."""
    from PIL import Image, UnidentifiedImageError  # Pillow ships with reportlab

    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if image.width < 50 or image.height < 50:  # logos, rules and other decorations
                return None
            image.thumbnail((_MAX_IMAGE_SIDE, _MAX_IMAGE_SIDE))
            out = io.BytesIO()
            image.convert("RGB").save(out, format="JPEG", quality=85)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def scanned_pages(file_type: str, data: bytes, max_pages: int) -> list[tuple[int | None, list[bytes]]]:
    """Images to OCR: for a PDF, the embedded images of each page that has almost no text layer (a scan); for an
    image upload, the image itself. Returns (page number, images) pairs, at most max_pages of them."""
    if file_type in IMAGE_TYPES:
        image = _normalise_image(data)
        return [(None, [image])] if image else []
    if file_type != "pdf":
        return []
    result: list[tuple[int | None, list[bytes]]] = []
    try:
        reader = PdfReader(io.BytesIO(data))
        for number, page in enumerate(reader.pages, start=1):
            if len(result) >= max_pages:
                break
            if len((page.extract_text() or "").strip()) >= 20:
                continue
            images = [img for img in (_normalise_image(i.data) for i in page.images[:3]) if img]
            if images:
                result.append((number, images))
    except Exception as exc:  # parser libraries raise many exception types
        raise IngestionError(f"Could not read the scanned pages: {exc.__class__.__name__}") from exc
    return result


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
