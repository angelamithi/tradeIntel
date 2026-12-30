"""Mail provider adapter.

FileMailer is a SANDBOX adapter: it writes messages to a local folder and sends nothing. Settings refuse it in
staging and production.
"""

import smtplib
import ssl
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from app.core.config import get_settings


class Mailer(Protocol):
    def send(self, message: EmailMessage) -> None: ...


class FileMailer:
    def __init__(self, directory: str) -> None:
        self.directory = Path(directory)

    def send(self, message: EmailMessage) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        name = f"{time.time_ns()}-{uuid4().hex[:8]}"
        partial = self.directory / f"{name}.partial"
        partial.write_bytes(bytes(message))
        partial.rename(self.directory / f"{name}.eml")


class SmtpMailer:
    def send(self, message: EmailMessage) -> None:
        s = get_settings()
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            if s.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(message)


def get_mailer() -> Mailer:
    s = get_settings()
    return SmtpMailer() if s.mail_backend == "smtp" else FileMailer(s.mail_file_dir)


def build(to: str, subject: str, text: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = get_settings().mail_from
    message["To"] = to
    # EmailMessage rejects line breaks in headers; collapse them so a tenant name cannot cause a failure.
    message["Subject"] = " ".join(subject.split())
    message.set_content(text)
    return message
