"""Malware scanning. FAIL CLOSED: anything other than an explicit "clean" verdict leaves the file unusable.

ClamdScanner speaks the clamd INSTREAM protocol. It is verified here against a protocol-faithful FAKE clamd and never
against a real ClamAV (no signature database / network in the authoring sandbox). Operational note: clamd's StreamMaxLength
(default 25 MB) must be raised to at least the upload limit (100 MB) or large files will report ERROR and stay pending.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.config import Settings

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


@dataclass(frozen=True)
class ScanResult:
    status: str  # clean | infected | error
    detail: str
    engine: str


class Scanner(Protocol):
    def scan(self, path: Path) -> ScanResult: ...


class ClamdScanner:
    engine = "clamd"

    def __init__(self, host: str, port: int, timeout: int = 60) -> None:
        self.host, self.port, self.timeout = host, port, timeout

    def scan(self, path: Path) -> ScanResult:
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as s, path.open("rb") as f:
                s.sendall(b"zINSTREAM\0")
                while chunk := f.read(65536):
                    s.sendall(struct.pack("!I", len(chunk)) + chunk)
                s.sendall(struct.pack("!I", 0))
                buf = b""
                while not buf.endswith(b"\0"):
                    part = s.recv(4096)
                    if not part:
                        break
                    buf += part
        except OSError as exc:
            return ScanResult("error", f"scanner unreachable: {exc.__class__.__name__}", self.engine)
        reply = buf.rstrip(b"\0").decode("utf-8", "replace").strip()
        if reply.endswith("OK"):
            return ScanResult("clean", "OK", self.engine)
        if reply.endswith("FOUND"):
            return ScanResult("infected", reply.removeprefix("stream:").removesuffix("FOUND").strip(), self.engine)
        return ScanResult("error", reply[:200] or "empty reply", self.engine)


class DevEicarScanner:
    """DEV/TEST ONLY: recognises just the EICAR test string. Refused by settings validation in staging/production."""

    engine = "dev-eicar"

    def scan(self, path: Path) -> ScanResult:
        data = path.read_bytes()
        return (
            ScanResult("infected", "Eicar-Test-Signature", self.engine)
            if EICAR in data
            else ScanResult("clean", "OK (dev scanner: EICAR only)", self.engine)
        )


def make_scanner(settings: Settings) -> Scanner:
    if settings.scanner == "dev-eicar":
        return DevEicarScanner()
    return ClamdScanner(settings.clamd_host, settings.clamd_port, settings.clamd_timeout_seconds)
