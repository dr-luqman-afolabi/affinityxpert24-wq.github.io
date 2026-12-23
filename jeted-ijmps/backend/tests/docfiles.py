"""Synthetic documents for B2 tests (built in memory; no real manuscripts, no third-party files)."""

from __future__ import annotations

import io
import zipfile

import pikepdf

CT = (
    '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)
RELS = (
    '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail" Target="docProps/thumbnail.jpeg"/>'
    "</Relationships>"
)


def make_docx(
    author: str = "Amina Uwase",
    company: str = "University of Kigali",
    body: str = "A study of enterprise growth in Rwanda.",
    *,
    comment_author: str | None = None,
    macro: bool = False,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    comments = (
        f'<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:comment w:id="0" w:author="{comment_author}" w:initials="AU"><w:p/></w:comment></w:comments>'
        if comment_author
        else None
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr(
            "word/document.xml",
            f'<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body></w:document>',
        )
        z.writestr(
            "docProps/core.xml",
            '<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>'
            + author
            + "</dc:creator><cp:lastModifiedBy>"
            + author
            + "</cp:lastModifiedBy><dc:title>Untitled</dc:title></cp:coreProperties>",
        )
        z.writestr(
            "docProps/app.xml",
            f'<?xml version="1.0"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Word</Application><Company>{company}</Company></Properties>',
        )
        z.writestr("docProps/thumbnail.jpeg", b"\xff\xd8\xff\xe0fake-thumbnail-of-first-page")
        if comments:
            z.writestr("word/comments.xml", comments)
        if macro:
            z.writestr("word/vbaProject.bin", b"\x00macro")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def make_pdf(author: str = "Amina Uwase", body_marker: str = "", pages: int = 1) -> bytes:
    pdf = pikepdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(200, 200))
    pdf.docinfo["/Author"] = author
    pdf.docinfo["/Creator"] = f"Word of {author}"
    with pdf.open_metadata() as meta:
        meta["dc:creator"] = [author]
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def make_pdf_with_js() -> bytes:
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(100, 100))
    pdf.Root.OpenAction = pikepdf.Dictionary(S=pikepdf.Name.JavaScript, JS=pikepdf.String("app.alert(1)"))
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def make_xlsx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("xl/workbook.xml", "<workbook/>")
    return buf.getvalue()


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


EICAR_BYTES = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
