"""Runtime configuration (12-factor: everything comes from environment variables prefixed JETED_)."""

import base64
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-only-secret-not-for-production-use-0123456789"
DEV_MFA_KEY = base64.b64encode(b"dev-only-mfa-key-32-bytes-long!!").decode()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JETED_", env_file=".env", extra="ignore")

    env: str = "dev"  # dev | test | staging | production
    database_url: str = "postgresql+psycopg://jeted_app@127.0.0.1:5432/jeted"
    policy_path: str | None = None  # defaults to backend/policy.json
    default_journal: str = "JETED"
    public_base_url: str = "http://localhost:8000"  # used in emailed links
    ai_external_allowed: bool = False  # deployment kill-switch: DOI-registry lookups (identifiers only) may leave the system; the journal must also enable them
    article_url_template: str = "{base}/api/v1/public/articles/{id}/html"  # canonical landing page (DOIs and Scholar point here); {base}=public_base_url
    mail_from: str = "JETED@uok.ac.rw"  # sender / reply-to for system email (the journal's editorial office)

    # secrets — required (and validated) outside dev/test
    secret_key: str = DEV_SECRET  # HMAC for CSRF tokens
    mfa_key: str = DEV_MFA_KEY  # base64, 32 bytes: AES-GCM key protecting TOTP secrets at rest

    # sessions
    session_max_hours: int = 12
    session_idle_minutes: int = 60
    cookie_name: str = "jeted_session"
    cookie_secure: bool = True
    email_token_hours: int = 24

    # outgoing mail (the worker sends; request handlers only queue)
    mail_transport: str = "file"  # smtp | file (file = dev only: writes .eml files, sends nothing)
    mail_dir: str = "./var/mail"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""  # from the secret manager, never from git
    smtp_starttls: bool = True
    mail_max_attempts: int = 5
    worker_interval_seconds: int = 30

    # file storage and malware scanning (fail closed: an unscanned file is never served or shown to reviewers)
    storage_backend: str = "local"  # local | s3
    storage_root: str = "./var/storage"  # local backend only
    s3_bucket: str = ""
    s3_endpoint: str = ""  # e.g. a MinIO URL; empty = AWS
    s3_region: str = "us-east-1"
    scanner: str = "clamd"  # clamd | dev-eicar (dev/test only: detects only the EICAR test string)
    clamd_host: str = "127.0.0.1"
    clamd_port: int = 3310
    clamd_timeout_seconds: int = 60
    # PDFs and DOCX are read into memory for anonymisation; refuse absurd inputs first
    max_zip_uncompressed_mb: int = 500

    # ORCID OAuth (unset => feature reports 503, never silently "verifies")
    orcid_client_id: str = ""
    orcid_client_secret: str = ""
    orcid_base_url: str = "https://orcid.org"

    @property
    def docs_enabled(self) -> bool:
        return self.env != "production"

    @property
    def is_hardened(self) -> bool:
        return self.env in {"staging", "production"}

    @model_validator(mode="after")
    def _require_real_secrets(self) -> "Settings":
        if self.is_hardened:
            if self.secret_key == DEV_SECRET or len(self.secret_key) < 32:
                raise ValueError("JETED_SECRET_KEY must be set to a random value of at least 32 characters")
            if self.mfa_key == DEV_MFA_KEY or len(base64.b64decode(self.mfa_key)) != 32:
                raise ValueError("JETED_MFA_KEY must be a base64-encoded random 32-byte key")
            if self.scanner == "dev-eicar":
                raise ValueError(
                    "JETED_SCANNER=dev-eicar detects only the EICAR test string; use clamd in staging/production"
                )
            if not self.cookie_secure:
                raise ValueError("JETED_COOKIE_SECURE cannot be disabled in staging/production")
            if self.mail_transport != "smtp" or not self.smtp_host:
                raise ValueError("JETED_MAIL_TRANSPORT=smtp and JETED_SMTP_HOST are required in staging/production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
