"""Reviewer copies: remove author-identifying METADATA from DOCX and PDF, and detect remaining identity leaks.

What this does and does NOT do (also stated to users in the B2 report):
  * removes document properties (creator, last-modified-by, company, manager, title, custom props), tracked-change and comment
    author names/initials, people lists, custom XML, the DOCX thumbnail; for PDF: Info dictionary, XMP, PieceInfo, annotation authors;
  * does NOT scrub image EXIF, embedded OLE objects, or names written in the body text — the latter is only DETECTED (advisory)
    by `body_text_hits`, and an editor must judge it;
  * output validity was checked structurally (zip + well-formed XML + pikepdf reopen), NOT by opening it in Word/LibreOffice.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pikepdf
import pypdf

_CORE_DROP = (
    "dc:creator",
    "cp:lastModifiedBy",
    "dc:title",
    "dc:subject",
    "dc:description",
    "cp:keywords",
    "cp:category",
    "cp:contentStatus",
    "cp:lastPrinted",
)
_APP_DROP = ("Company", "Manager", "HyperlinkBase", "TitlesOfParts", "HeadingPairs", "Template")
_EMPTY_CUSTOM = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
    b'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"/>'
)
_EMPTY_PEOPLE = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w15:people xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"/>'
_EMPTY_XML = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><root/>'


def _drop_elements(xml: str, names: tuple[str, ...]) -> str:
    for n in names:
        xml = re.sub(rf"<{n}(?:\s[^>]*)?/>", "", xml)
        xml = re.sub(rf"<{n}(?:\s[^>]*)?>.*?</{n}>", "", xml, flags=re.DOTALL)
    return xml


def _scrub_docx_part(name: str, data: bytes, report: list[str]) -> bytes | None:
    low = name.lower()
    if low == "docprops/core.xml":
        report.append("core properties")
        return _drop_elements(data.decode("utf-8"), _CORE_DROP).encode("utf-8")
    if low == "docprops/app.xml":
        report.append("application properties")
        return _drop_elements(data.decode("utf-8"), _APP_DROP).encode("utf-8")
    if low == "docprops/custom.xml":
        report.append("custom properties")
        return _EMPTY_CUSTOM
    if low.startswith("docprops/thumbnail"):
        report.append("thumbnail")
        return None  # part dropped; its relationship is removed in _rels/.rels
    if low == "word/people.xml":
        report.append("people list")
        return _EMPTY_PEOPLE
    if low.startswith("customxml/") and low.endswith(".xml") and "_rels" not in low:
        report.append("custom XML")
        return _EMPTY_XML
    if low.startswith("word/") and low.endswith(".xml"):
        text = data.decode("utf-8")
        new = re.sub(r'(w1?[0-9]*:author)="[^"]*"', r'\1="Anonymous"', text)
        new = re.sub(r'(w:initials)="[^"]*"', r'\1="A"', new)
        new = re.sub(r'(w1?[0-9]*:userId)="[^"]*"', r'\1=""', new)
        if new != text:
            report.append(f"review authorship in {name}")
        return new.encode("utf-8")
    return data


def _strip_docx(src: Path, dst: Path) -> list[str]:
    report: list[str] = []
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "_rels/.rels":
                data = re.sub(rb"<Relationship\s[^>]*thumbnail[^>]*/>", b"", data, flags=re.IGNORECASE)
            out = _scrub_docx_part(info.filename, data, report) if info.filename != "_rels/.rels" else data
            if out is not None:
                zout.writestr(info.filename, out)
    return sorted(set(report))


def _strip_pdf(src: Path, dst: Path) -> list[str]:
    report: list[str] = []
    with pikepdf.open(src) as pdf:
        if len(pdf.docinfo):
            report.append("Info dictionary")
        for k in list(pdf.docinfo.keys()):
            del pdf.docinfo[k]
        if "/Metadata" in pdf.Root:
            report.append("XMP metadata")
            del pdf.Root["/Metadata"]
        for page in pdf.pages:
            for k in ("/PieceInfo", "/Metadata"):
                if k in page:
                    del page[k]
                    report.append(f"page {k[1:]}")
            for annot in page.get("/Annots", []):
                if "/T" in annot:
                    del annot["/T"]
                    report.append("annotation authors")
        pdf.save(dst, linearize=False, deterministic_id=True)
    return sorted(set(report))


def make_reviewer_copy(src: Path, ext: str, dst: Path) -> list[str]:
    """Write an anonymised copy of `src` to `dst`; returns what was removed. Raises ValueError if the result is not well formed."""
    removed = _strip_docx(src, dst) if ext == "docx" else _strip_pdf(src, dst) if ext == "pdf" else None
    if removed is None:
        raise ValueError(f"cannot anonymise .{ext}")
    _selfcheck(dst, ext)
    return removed


def _selfcheck(path: Path, ext: str) -> None:
    if ext == "docx":
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                raise ValueError("anonymised DOCX is corrupt")
            for n in z.namelist():
                if n.endswith((".xml", ".rels")):
                    ElementTree.fromstring(z.read(n))  # raises ParseError if not well formed
            if "word/document.xml" not in z.namelist():
                raise ValueError("anonymised DOCX lost its body")
    else:
        with pikepdf.open(path) as pdf:
            if not len(pdf.pages):
                raise ValueError("anonymised PDF has no pages")


# ---------------------------------------------------------------- detection (used by the technical check and the tests)
def _metadata_blobs(path: Path, ext: str) -> dict[str, str]:
    blobs: dict[str, str] = {}
    if ext == "docx":
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                low = n.lower()
                if low.startswith(("docprops/", "customxml/")) or low in {"word/people.xml", "word/comments.xml"}:
                    blobs[n] = z.read(n).decode("utf-8", "replace")
                elif low.startswith("word/") and low.endswith(".xml"):
                    attrs = re.findall(
                        r'w1?[0-9]*:(?:author|initials|userId)="([^"]*)"', z.read(n).decode("utf-8", "replace")
                    )
                    if attrs:
                        blobs[n + " (authorship attributes)"] = " ".join(attrs)
    elif ext == "pdf":
        with pikepdf.open(path) as pdf:
            blobs["Info"] = " ".join(f"{k}={v}" for k, v in pdf.docinfo.items())
            if "/Metadata" in pdf.Root:
                blobs["XMP"] = bytes(pdf.Root.Metadata.read_bytes()).decode("utf-8", "replace")
            for i, page in enumerate(pdf.pages):
                for annot in page.get("/Annots", []):
                    if "/T" in annot:
                        blobs[f"page {i + 1} annotation"] = str(annot["/T"])
    return blobs


def find_identity_leaks(path: Path, ext: str, tokens: list[str]) -> list[str]:
    """Metadata locations that still contain any identity token (case-insensitive). Empty list = clean."""
    needles = [t.lower() for t in tokens if len(t.strip()) >= 3]
    return [
        f"{where}: '{t}'" for where, blob in _metadata_blobs(path, ext).items() for t in needles if t in blob.lower()
    ]


def body_text(path: Path, ext: str, max_pages: int = 60) -> str:
    if ext == "docx":
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", " ", xml)
    reader = pypdf.PdfReader(str(path))
    return " ".join((p.extract_text() or "") for p in reader.pages[:max_pages])


def body_text_hits(path: Path, ext: str, tokens: list[str]) -> list[str]:
    """Advisory: identity tokens that appear in the BODY text (not removed automatically — an editor decides)."""
    try:
        text = body_text(path, ext).lower()
    except Exception:  # noqa: BLE001 - unreadable text layer is not an identity finding
        return []
    return sorted({t for t in tokens if len(t.strip()) >= 4 and t.lower() in text})
