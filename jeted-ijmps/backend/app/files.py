"""Upload validation by CONTENT (not the file name): type sniffing, active-content and archive-bomb rejection."""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pikepdf

KIND_EXT = {
    "manuscript": {"docx", "pdf"},
    "titlepage": {"docx", "pdf"},
    "cover": {"docx", "pdf", "txt"},
    "response": {"docx", "pdf"},
    "dataset": {"csv", "xlsx", "zip", "txt"},
    "supplementary": {"docx", "pdf", "csv", "xlsx", "zip", "txt"},
}
UPLOADABLE_KINDS = frozenset(KIND_EXT)  # what AUTHORS may upload
GALLEY_EXT = {"galley_pdf": {"pdf"}, "galley_xml": {"xml"}}  # what PRODUCTION may upload (never offered to authors)
_BAD_NAMES = re.compile(r"\.(exe|dll|bat|cmd|com|scr|msi|js|jse|vbs|vbe|ps1|sh|jar|app|lnk|hta|iso)$", re.IGNORECASE)
_PDF_ACTIVE_ACTIONS = {"/JavaScript", "/Launch", "/SubmitForm", "/ImportData", "/GoToR", "/GoToE", "/Rendition"}


class FileRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class FileInfo:
    ext: str
    pages: int | None = None


def safe_display_name(name: str) -> str:
    """The user's file name is DISPLAY-ONLY metadata: stripped of paths and control characters, never used as a storage key."""
    base = re.split(r"[\\/]", name)[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
    return base[:200] or "file"


def extension(name: str) -> str:
    return safe_display_name(name).rsplit(".", 1)[-1].lower() if "." in name else ""


def _zip_checks(path: Path, max_uncompressed_mb: int) -> zipfile.ZipFile:
    if not zipfile.is_zipfile(path):
        raise FileRejected("not_a_zip", "The file is not a valid archive/Office document.")
    z = zipfile.ZipFile(path)
    infos = z.infolist()
    if len(infos) > 5000:
        raise FileRejected("archive_too_large", "The archive has too many entries.")
    total = sum(i.file_size for i in infos)
    if total > max_uncompressed_mb * 1048576:
        raise FileRejected("archive_too_large", "The archive expands to too much data.")
    for i in infos:
        if i.flag_bits & 0x1:
            raise FileRejected(
                "encrypted", "Password-protected archives cannot be scanned. Remove the password and upload again."
            )
        if i.compress_size and i.file_size / i.compress_size > 200 and i.file_size > 10_000_000:
            raise FileRejected("archive_bomb", "The archive has a suspicious compression ratio.")
        if i.filename.startswith("/") or ".." in i.filename.split("/"):
            raise FileRejected("unsafe_archive", "The archive contains unsafe paths.")
    return z


def _pdf_checks(path: Path) -> int:
    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError as exc:
        raise FileRejected(
            "encrypted",
            "Password-protected PDFs cannot be scanned or anonymised. Remove the password and upload again.",
        ) from exc
    except pikepdf.PdfError as exc:
        raise FileRejected("corrupt", "The PDF is damaged or not a valid PDF.") from exc
    with pdf:
        root = pdf.Root
        if "/OpenAction" in root or "/AA" in root or ("/Names" in root and "/JavaScript" in root.Names):
            raise FileRejected("active_content", "PDFs with scripts or automatic actions are not accepted.")
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Dictionary) and (
                "/JS" in obj
                or str(obj.get("/S", "")) in _PDF_ACTIVE_ACTIONS
                or str(obj.get("/Type", "")) == "/EmbeddedFile"
            ):
                raise FileRejected(
                    "active_content", "PDFs with scripts, launch actions or embedded files are not accepted."
                )
        return len(pdf.pages)


def inspect_upload(
    path: Path, filename: str, kind: str, allowed_ext: frozenset[str], max_uncompressed_mb: int = 500
) -> FileInfo:
    kinds = {**KIND_EXT, **GALLEY_EXT}
    if kind not in kinds:
        raise FileRejected("bad_kind", "Unknown file kind.")
    ext = extension(filename)
    if (ext not in allowed_ext and kind not in GALLEY_EXT) or ext not in kinds[kind]:
        raise FileRejected(
            "type_not_allowed",
            f"A .{ext or '?'} file is not accepted for '{kind}' (allowed: {', '.join(sorted(kinds[kind]))}).",
        )
    if path.stat().st_size == 0:
        raise FileRejected("empty", "The file is empty.")
    head = path.read_bytes()[:1024]
    if ext == "pdf":
        if not head.startswith(b"%PDF-"):
            raise FileRejected("content_mismatch", "The file is not a PDF although its name says so.")
        return FileInfo(ext, _pdf_checks(path))
    if ext in {"docx", "xlsx"}:
        with _zip_checks(path, max_uncompressed_mb) as z:
            names = set(z.namelist())
            need = "word/document.xml" if ext == "docx" else "xl/workbook.xml"
            if "[Content_Types].xml" not in names or need not in names:
                raise FileRejected("content_mismatch", f"The file is not a valid .{ext} document.")
            if any("vbaproject" in n.lower() or n.lower().endswith(".bin") and "macro" in n.lower() for n in names):
                raise FileRejected("macros", "Documents containing macros are not accepted.")
        return FileInfo(ext)
    if ext == "zip":
        with _zip_checks(path, max_uncompressed_mb) as z:
            if any(_BAD_NAMES.search(n) for n in z.namelist()):
                raise FileRejected("executable_content", "The archive contains executable or script files.")
        return FileInfo(ext)
    if ext == "xml":
        return _xml_galley_checks(path)
    # csv / txt
    sample = path.read_bytes()[:65536]
    if b"\x00" in sample:
        raise FileRejected("content_mismatch", "The file is not plain text.")
    try:
        sample.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # a multi-byte character may be cut at the 64 KB boundary; only complain if the error is not at the very end
        if exc.start < len(sample) - 4:
            raise FileRejected("encoding", "Text files must be UTF-8.") from exc
    return FileInfo(ext)


def _xml_galley_checks(path: Path) -> FileInfo:
    """A JATS/XML galley: well-formed, no DTD or entities (no entity-expansion or external-file tricks), size-bounded."""
    from lxml import etree

    if path.stat().st_size > 50 * 1024 * 1024:
        raise FileRejected("too_large", "An XML galley may be at most 50 MB.")
    head = path.read_bytes()[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise FileRejected("active_content", "XML galleys with a DOCTYPE or entity declarations are not accepted.")
    try:
        root = etree.parse(
            str(path), etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
        ).getroot()
    except etree.XMLSyntaxError as exc:
        raise FileRejected("corrupt", "The XML is not well-formed.") from exc
    if etree.QName(root).localname != "article":
        raise FileRejected("content_mismatch", "A JATS galley must have an <article> root element.")
    return FileInfo("xml")
