from dataclasses import dataclass
from os import environ
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    data: Path = Path("data")
    origin: str = "https://scripter.pwserver.ipv64.de"
    public_registration: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_implicit_tls: bool = False
    body_limit: int = 32 * 1024**2
    file_limit: int = 12 * 1024**2
    project_limit: int = 64 * 1024**2
    database_limit: int = 512 * 1024**2
    history_limit: int = 30
    manifest_limit: int = 8 * 1024**2
    rate_window: int = 900
    rate_global_limit: int = 1200
    rate_row_limit: int = 2048
    rate_peer_multiplier: int = 1

    @property
    def archive_limit(self):
        # Headroom for duplicate ZIP headers and the manifest.
        return self.project_limit + self.manifest_limit + 1024**2

    @property
    def spool(self):
        return self.data / "spool"

    @property
    def database(self):
        return self.data / "scripter.sqlite3"

    @classmethod
    def from_env(cls):
        def flag(name):
            value = environ.get(name, "false").lower()
            if value not in ("true", "false"):
                raise ValueError(f"{name} must be true or false")
            return value == "true"

        password = environ.get("SCRIPTER_SMTP_PASSWORD_FILE")
        return cls(
            data=Path(environ.get("SCRIPTER_DATA", "/var/lib/scripter")),
            origin=environ.get("SCRIPTER_ORIGIN", cls.origin).rstrip("/"),
            public_registration=flag("SCRIPTER_PUBLIC_REGISTRATION"),
            smtp_host=environ.get("SCRIPTER_SMTP_HOST", ""),
            smtp_port=int(environ.get("SCRIPTER_SMTP_PORT", "587")),
            smtp_user=environ.get("SCRIPTER_SMTP_USER", ""),
            smtp_password=Path(password).read_text().rstrip("\r\n") if password else "",
            smtp_from=environ.get("SCRIPTER_SMTP_FROM", ""),
            smtp_implicit_tls=flag("SCRIPTER_SMTP_IMPLICIT_TLS"),
            body_limit=int(environ.get("SCRIPTER_BODY_LIMIT", cls.body_limit)),
            file_limit=int(environ.get("SCRIPTER_FILE_LIMIT", cls.file_limit)),
            project_limit=int(environ.get("SCRIPTER_PROJECT_LIMIT", cls.project_limit)),
            database_limit=int(environ.get("SCRIPTER_DATABASE_LIMIT", cls.database_limit)),
            history_limit=int(environ.get("SCRIPTER_HISTORY_LIMIT", cls.history_limit)),
            manifest_limit=int(environ.get("SCRIPTER_MANIFEST_LIMIT", cls.manifest_limit)),
            rate_global_limit=int(environ.get("SCRIPTER_RATE_GLOBAL_LIMIT", cls.rate_global_limit)),
            rate_row_limit=int(environ.get("SCRIPTER_RATE_ROW_LIMIT", cls.rate_row_limit)),
            rate_peer_multiplier=int(environ.get("SCRIPTER_RATE_PEER_MULTIPLIER", cls.rate_peer_multiplier)),
        )

    def __post_init__(self):
        origin = urlsplit(self.origin)
        if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.path or origin.query or origin.fragment:
            raise ValueError("SCRIPTER_ORIGIN must be an HTTPS origin")
        if not (0 < self.file_limit <= self.body_limit <= self.project_limit <= self.database_limit):
            raise ValueError("Expected file_limit <= body_limit <= project_limit <= database_limit")
        if self.body_limit > 64 * 1024**2 or not (1 <= self.history_limit <= 100):
            raise ValueError("Request or history limit out of range")

        if not (0 < self.manifest_limit <= min(self.project_limit, 16 * 1024**2)):
            raise ValueError("Manifest limit out of range")
        if not (2 <= self.rate_row_limit <= 10000 and 1 <= self.rate_global_limit <= 10000
                and 1 <= self.rate_peer_multiplier <= 8 and 1 <= self.rate_window <= 86400):
            raise ValueError("Rate limits out of range")
