"""B2 file layer (no database): content validation, anonymisation, scanners, storage."""

from __future__ import annotations

import io
import socket
import struct
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pikepdf
import pytest

from app.anonymise import body_text_hits, find_identity_leaks, make_reviewer_copy
from app.files import FileRejected, extension, inspect_upload, safe_display_name
from app.scan import ClamdScanner, DevEicarScanner
from app.storage import LocalStorage, S3Storage, check_key
from tests.docfiles import EICAR_BYTES, make_docx, make_pdf, make_pdf_with_js, make_xlsx, make_zip

ALLOWED = frozenset({"csv", "docx", "pdf", "txt", "xlsx", "zip"})


def put(tmp_path: Path, name: str, data: bytes) -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


def check(tmp_path: Path, filename: str, data: bytes, kind: str = "manuscript", **kw: int) -> str | None:
    """Return the rejection code, or None if accepted."""
    try:
        inspect_upload(put(tmp_path, "up", data), filename, kind, ALLOWED, **kw)
    except FileRejected as exc:
        return exc.code
    return None


# ------------------------------------------------------------------ content validation
def test_valid_documents_are_accepted(tmp_path: Path) -> None:
    assert check(tmp_path, "paper.docx", make_docx()) is None
    assert check(tmp_path, "paper.pdf", make_pdf(pages=3)) is None
    assert check(tmp_path, "data.xlsx", make_xlsx(), "dataset") is None
    assert check(tmp_path, "data.csv", b"a,b\n1,2\n", "dataset") is None
    assert check(tmp_path, "data.zip", make_zip({"a.csv": b"1,2"}), "dataset") is None


def test_pdf_page_count_is_read(tmp_path: Path) -> None:
    assert inspect_upload(put(tmp_path, "p", make_pdf(pages=3)), "x.pdf", "manuscript", ALLOWED).pages == 3


@pytest.mark.parametrize(
    ("filename", "data", "kind", "code"),
    [
        ("paper.exe", b"MZ" + b"\0" * 50, "manuscript", "type_not_allowed"),
        ("paper.doc", b"\xd0\xcf\x11\xe0", "manuscript", "type_not_allowed"),
        ("paper", b"x", "manuscript", "type_not_allowed"),
        ("notes.docx", b"just text", "manuscript", "not_a_zip"),
        ("fake.pdf", b"<html>not a pdf</html>", "manuscript", "content_mismatch"),
        ("empty.pdf", b"", "manuscript", "empty"),
        ("data.csv", b"\x00\x01\x02binary", "dataset", "content_mismatch"),
        ("paper.docx", make_docx(macro=True), "manuscript", "macros"),
        ("paper.pdf", make_pdf_with_js(), "manuscript", "active_content"),
        ("data.zip", make_zip({"run.exe": b"MZ"}), "dataset", "executable_content"),
        ("data.zip", make_zip({"../../etc/passwd": b"x"}), "dataset", "unsafe_archive"),
        ("data.xlsx", make_docx(), "dataset", "content_mismatch"),
        ("data.xlsx", make_zip({"x": b"1"}), "dataset", "content_mismatch"),
    ],
)
def test_bad_uploads_are_rejected(tmp_path: Path, filename: str, data: bytes, kind: str, code: str) -> None:
    assert check(tmp_path, filename, data, kind) == code


def test_extension_must_suit_the_kind(tmp_path: Path) -> None:
    # a dataset spreadsheet cannot be passed off as the manuscript
    assert check(tmp_path, "data.xlsx", make_xlsx(), "manuscript") == "type_not_allowed"
    assert check(tmp_path, "paper.docx", make_docx(), "dataset") == "type_not_allowed"


def test_zip_bombs_are_rejected(tmp_path: Path) -> None:
    # (a) expands past the configured ceiling
    big = make_zip({"zeros.csv": b"0" * (3 * 1024 * 1024)})
    assert len(big) < 20_000  # ~200:1
    assert check(tmp_path, "big.zip", big, "dataset", max_uncompressed_mb=2) == "archive_too_large"
    # (b) within the ceiling but an absurd compression ratio
    ratio = make_zip({"zeros.csv": b"0" * (12 * 1024 * 1024)})
    assert check(tmp_path, "ratio.zip", ratio, "dataset") == "archive_bomb"


def test_encrypted_pdf_is_rejected(tmp_path: Path) -> None:
    pdf = pikepdf.new()
    pdf.add_blank_page()
    buf = io.BytesIO()
    pdf.save(buf, encryption=pikepdf.Encryption(owner="o", user="u"))
    assert check(tmp_path, "locked.pdf", buf.getvalue()) == "encrypted"


def test_display_names_cannot_traverse() -> None:
    assert safe_display_name("../../etc/passwd") == "passwd"
    assert safe_display_name("C:\\Users\\a\\paper.docx") == "paper.docx"
    assert "\x00" not in safe_display_name("pa\x00per.docx")
    assert extension("A.B.DOCX") == "docx"


# ------------------------------------------------------------------ anonymisation
def test_docx_reviewer_copy_has_no_author_metadata(tmp_path: Path) -> None:
    src = put(
        tmp_path,
        "in.docx",
        make_docx(author="Amina Uwase", company="University of Kigali", comment_author="Amina Uwase"),
    )
    tokens = ["amina", "uwase", "university of kigali"]
    assert find_identity_leaks(src, "docx", tokens), "fixture must contain leaks, otherwise this test proves nothing"
    dst = tmp_path / "out.docx"
    removed = make_reviewer_copy(src, "docx", dst)
    assert find_identity_leaks(dst, "docx", tokens) == []
    assert {"core properties", "application properties", "thumbnail"} <= set(removed)
    with zipfile.ZipFile(dst) as z:
        assert not any("thumbnail" in n.lower() for n in z.namelist())
        assert b"thumbnail" not in z.read("_rels/.rels").lower()
        assert "enterprise growth" in z.read("word/document.xml").decode()  # the content survives


def test_pdf_reviewer_copy_has_no_author_metadata(tmp_path: Path) -> None:
    src = put(tmp_path, "in.pdf", make_pdf(author="Amina Uwase"))
    assert find_identity_leaks(src, "pdf", ["amina"])
    dst = tmp_path / "out.pdf"
    make_reviewer_copy(src, "pdf", dst)
    assert find_identity_leaks(dst, "pdf", ["amina", "uwase"]) == []
    with pikepdf.open(dst) as pdf:
        assert len(pdf.pages) == 1


def test_body_text_names_are_detected_not_removed(tmp_path: Path) -> None:
    src = put(tmp_path, "in.docx", make_docx(body="We thank Amina Uwase of the University of Kigali."))
    dst = tmp_path / "out.docx"
    make_reviewer_copy(src, "docx", dst)
    assert find_identity_leaks(dst, "docx", ["amina"]) == []  # metadata clean...
    assert "amina" in body_text_hits(
        dst, "docx", ["amina", "nobody"]
    )  # ...but the body still names the author, and is flagged


def test_unsupported_type_cannot_be_anonymised(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot anonymise"):
        make_reviewer_copy(put(tmp_path, "a.csv", b"1"), "csv", tmp_path / "o.csv")


# ------------------------------------------------------------------ scanners
def test_dev_eicar_scanner(tmp_path: Path) -> None:
    s = DevEicarScanner()
    assert s.scan(put(tmp_path, "a", b"hello")).status == "clean"
    assert s.scan(put(tmp_path, "b", b"prefix" + EICAR_BYTES)).status == "infected"


class FakeClamd:
    """A protocol-faithful clamd: speaks zINSTREAM, replies 'stream: OK' / '<sig> FOUND' / 'ERROR'. NOT a real ClamAV."""

    def __init__(self, mode: str = "scan") -> None:
        self.mode, self.sock = mode, socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.received: list[bytes] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                cmd = b""
                while not cmd.endswith(b"\0"):
                    cmd += conn.recv(1)
                assert cmd == b"zINSTREAM\0"
                data = b""
                while True:
                    hdr = conn.recv(4, socket.MSG_WAITALL)
                    (n,) = struct.unpack("!I", hdr)
                    if n == 0:
                        break
                    data += conn.recv(n, socket.MSG_WAITALL)
                self.received.append(data)
                if self.mode == "error":
                    conn.sendall(b"INSTREAM size limit exceeded. ERROR\0")
                elif self.mode == "hangup":
                    pass
                elif EICAR_BYTES in data:
                    conn.sendall(b"stream: Win.Test.EICAR_HDB-1 FOUND\0")
                else:
                    conn.sendall(b"stream: OK\0")

    def close(self) -> None:
        self.sock.close()


@pytest.fixture()
def clamd() -> Iterator[FakeClamd]:
    c = FakeClamd()
    yield c
    c.close()


def test_clamd_clean_and_found(tmp_path: Path, clamd: FakeClamd) -> None:
    s = ClamdScanner("127.0.0.1", clamd.port, 5)
    big = put(tmp_path, "big", b"x" * 300_000)  # forces several INSTREAM chunks
    assert s.scan(big).status == "clean"
    assert clamd.received[-1] == b"x" * 300_000  # every byte reached the scanner
    r = s.scan(put(tmp_path, "e", EICAR_BYTES))
    assert (r.status, r.detail) == ("infected", "Win.Test.EICAR_HDB-1")


def test_clamd_errors_fail_closed(tmp_path: Path) -> None:
    f = put(tmp_path, "a", b"x")
    assert ClamdScanner("127.0.0.1", 1, 1).scan(f).status == "error"  # nothing listening
    for mode in ("error", "hangup"):
        c = FakeClamd(mode)
        try:
            assert ClamdScanner("127.0.0.1", c.port, 5).scan(f).status == "error"
        finally:
            c.close()


# ------------------------------------------------------------------ storage
def test_storage_keys_cannot_escape() -> None:
    for bad in ("../x", "a/../../b", "/etc/passwd", "a//b", "", "A/B", "x" * 300, "a\0b"):
        with pytest.raises(ValueError):
            check_key(bad)
    check_key("m/3f2c0f9e-0000-4000-8000-000000000000/abc")


def test_local_storage_roundtrip(tmp_path: Path) -> None:
    st = LocalStorage(tmp_path / "root")
    src = put(tmp_path, "src", b"payload")
    st.put("m/a/b", src)
    assert st.exists("m/a/b")
    with st.open("m/a/b") as f:
        assert f.read() == b"payload"
    assert (tmp_path / "root" / "m" / "a" / "b").stat().st_mode & 0o077 == 0  # owner-only
    st.delete("m/a/b")
    st.delete("m/a/b")  # idempotent
    assert not st.exists("m/a/b")
    with pytest.raises(ValueError):
        st.put("../escape", src)


def test_s3_storage_against_moto(tmp_path: Path) -> None:
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
        client.create_bucket(Bucket="jeted")
        st = S3Storage(client, "jeted")
        src = put(tmp_path, "src", b"payload")
        st.put("m/a/b", src)
        assert st.exists("m/a/b")
        with st.open("m/a/b") as f:
            assert f.read() == b"payload"
        assert client.head_object(Bucket="jeted", Key="m/a/b")["ServerSideEncryption"] == "AES256"
        st.move("m/a/b", "m/a/c")
        assert not st.exists("m/a/b") and st.exists("m/a/c")
        st.delete("m/a/c")
        assert not st.exists("m/a/c")
