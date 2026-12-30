"""Runtime configuration. Every secret comes from the environment and has no default."""

from functools import lru_cache
from typing import Annotated, Literal, Self
from urllib.parse import quote

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Plane = Literal["auth", "app", "platform", "worker"]
CsvList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TI_", extra="ignore")

    # No default: a forgotten variable must stop the start, not select development behaviour.
    env: Literal["development", "test", "staging", "production"]
    log_level: str = "INFO"
    # Which release this is: the commit, set by the release script. Shown under Health.
    release: Annotated[str, Field(pattern=r"^[a-z0-9]{1,40}$")] = "development"

    db_host: str = "localhost"
    db_port: int = 6432
    db_name: str = "tradeintel"
    db_auth_password: SecretStr
    db_app_password: SecretStr
    db_platform_password: SecretStr
    db_worker_password: SecretStr
    db_pool_size: int = 10
    db_max_overflow: int = 5
    db_statement_timeout_ms: int = 15_000

    redis_state_url: SecretStr
    redis_cache_url: SecretStr
    # The queue of the workers, with a user of its own. The API does not have it.
    redis_queue_url: SecretStr | None = None

    # Comma separated Fernet keys. The first encrypts; the others only decrypt, which allows rotation.
    encryption_keys: SecretStr

    public_web_url: str = "http://localhost:5173"
    allowed_origins: CsvList = ["http://localhost:5173"]
    # Origins of the native app. They send bearer tokens and never cookies.
    native_origins: CsvList = ["https://localhost", "capacitor://localhost"]
    cookie_secure: bool = True

    access_token_ttl_seconds: int = 600
    refresh_idle_ttl_seconds: int = 86_400
    session_absolute_ttl_seconds: int = 7 * 86_400
    invitation_ttl_hours: int = 72
    password_reset_ttl_minutes: int = 30

    argon2_memory_kib: int = 65_536
    argon2_time_cost: int = 3
    argon2_parallelism: int = 4

    max_request_bytes: int = 1_048_576
    max_photo_bytes: int = 8 * 1_048_576
    # ClamAV daemon, as host:port. Empty: PDF files are marked as not scanned, and refused in production.
    clamav_address: Annotated[str, Field(pattern=r"^([a-z0-9.-]+:\d{2,5})?$")] = ""
    queue_timeout_seconds: float = 10.0
    user_rate_limit_per_minute: int = 600

    # Off unless chosen. "sandbox" is a local stand-in that sends nothing anywhere.
    ai_provider: Literal["off", "sandbox", "gemini"] = "off"
    ai_model: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.-]{0,60}$")] = "sandbox"
    # Needed by the AI worker only. The API never calls the provider and must not hold the key.
    ai_api_key: SecretStr = SecretStr("")
    # Statement by the operator that the processing contract and the transfer abroad were reviewed.
    ai_transfer_reviewed: bool = False
    ai_timeout_seconds: float = 40.0
    ai_max_output_tokens: int = 2048
    ai_request_token_budget: int = 30_000
    ai_tenant_token_ceiling: int = 5_000_000
    ai_user_requests_per_day: int = 50

    # Leaving: days until an organisation is closed after it asked, then until its records may be erased.
    closing_days: Annotated[int, Field(ge=1, le=365)] = 30
    erasing_days: Annotated[int, Field(ge=1, le=3650)] = 90
    export_days: Annotated[int, Field(ge=1, le=30)] = 7
    export_max_bytes: int = 4 * 1024**3

    # Workers answer Prometheus on this port. 0: they do not.
    worker_metrics_port: Annotated[int, Field(ge=0, le=65535)] = 0

    # Traces go to this OpenTelemetry collector (OTLP over HTTP). Empty: none are made.
    otlp_endpoint: Annotated[str, Field(pattern=r"^(https?://[a-z0-9.:-]+)?$")] = ""
    trace_ratio: Annotated[float, Field(ge=0, le=1)] = 0.1

    mail_backend: Literal["file", "smtp"] = "file"
    mail_file_dir: str = ".local/mail"
    mail_from: str = "TradeIntel <no-reply@tradeintel.example>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_starttls: bool = False

    @field_validator("allowed_origins", "native_origins", mode="before")
    @classmethod
    def _split(cls, v: object) -> object:
        return [p.strip().rstrip("/") for p in v.split(",") if p.strip()] if isinstance(v, str) else v

    @field_validator("encryption_keys")
    @classmethod
    def _valid_keys(cls, v: SecretStr) -> SecretStr:
        keys = [k for k in v.get_secret_value().split(",") if k]
        if not keys:
            raise ValueError("at least one encryption key is required")
        for key in keys:
            Fernet(key)
        return v

    @model_validator(mode="after")
    def _harden(self) -> Self:
        """Refuse to start a deployed environment with development settings."""
        if self.env not in ("staging", "production"):
            return self
        problems = []
        if not self.cookie_secure:
            problems.append("TI_COOKIE_SECURE must be true")
        if not self.public_web_url.startswith("https://"):
            problems.append("TI_PUBLIC_WEB_URL must use https")
        if any(o.startswith("http://") or o == "*" for o in self.allowed_origins):
            problems.append("TI_ALLOWED_ORIGINS must not contain http origins or a wildcard")
        if self.argon2_memory_kib < 19_456:
            problems.append("TI_ARGON2_MEMORY_KIB must be at least 19456")
        if self.ai_provider == "sandbox":
            problems.append("TI_AI_PROVIDER=sandbox is a stand-in; use off or gemini")
        if self.ai_provider == "gemini" and not self.ai_transfer_reviewed:
            problems.append("TI_AI_TRANSFER_REVIEWED must be true before data goes to Gemini")
        if self.mail_backend == "file":
            problems.append("TI_MAIL_BACKEND=file is a sandbox adapter")
        if self.mail_backend == "smtp" and not self.smtp_starttls:
            problems.append("TI_SMTP_STARTTLS must be true")
        for plane in ("auth", "app", "platform", "worker"):
            if len(getattr(self, f"db_{plane}_password").get_secret_value()) < 24:
                problems.append(f"TI_DB_{plane.upper()}_PASSWORD must have at least 24 characters")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def database_url(self, plane: Plane) -> str:
        password: SecretStr = getattr(self, f"db_{plane}_password")
        return (
            f"postgresql+psycopg://ti_{plane}:{quote(password.get_secret_value(), safe='')}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
