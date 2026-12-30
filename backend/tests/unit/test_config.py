import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings

GOOD = {
    "env": "production",
    "public_web_url": "https://app.tradeintel.example",
    "allowed_origins": "https://app.tradeintel.example",
    "cookie_secure": True,
    "argon2_memory_kib": 65536,
    "mail_backend": "smtp",
    "smtp_starttls": True,
    "encryption_keys": Fernet.generate_key().decode(),
    **{f"db_{p}_password": "x" * 32 for p in ("auth", "app", "platform", "worker")},
}


def test_production_accepts_hardened_settings():
    assert Settings(**GOOD).env == "production"


@pytest.mark.parametrize(
    "bad",
    [
        {"cookie_secure": False},
        {"public_web_url": "http://app.tradeintel.example"},
        {"allowed_origins": "*"},
        {"allowed_origins": "https://a.example,http://b.example"},
        {"argon2_memory_kib": 1024},
        {"mail_backend": "file"},
        {"smtp_starttls": False},
        {"db_app_password": "short"},
        {"encryption_keys": "not-a-key"},
        {"ai_provider": "sandbox"},
        {"ai_provider": "gemini", "ai_model": "gemini-x"},  # Transfer not reviewed
        {"ai_model": "../../evil?x="},
    ],
)
def test_production_refuses_development_settings(bad):
    with pytest.raises(ValidationError):
        Settings(**{**GOOD, **bad})


def test_secrets_are_not_shown_in_repr():
    assert "x" * 32 not in repr(Settings(**GOOD))
