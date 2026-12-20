"""Send email through Gmail (SMTP, SSL on port 465) with a Gmail APP password from simple/.env.

Never put the password in code. Required in simple/.env:
    GMAIL_ADDRESS        the Gmail account that sends the alerts
    GMAIL_APP_PASSWORD   its 16-letter app password (Google Account -> Security -> App passwords),
                         not the normal Gmail password

Check the setup (sends nothing):      python simple/mailer.py
Send one test email:                  python simple/mailer.py --to you@example.com
"""
import logging
import os
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

log = logging.getLogger(__name__)
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
TIMEOUT_S = 15


def configured() -> bool:
    return bool(os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD"))


def _password() -> str:
    return os.environ["GMAIL_APP_PASSWORD"].replace(" ", "").strip()   # Google shows it in groups of 4


def reason(exc: Exception) -> str:
    """Error class plus Gmail's reply, short. Gmail's replies never contain the password."""
    if isinstance(exc, smtplib.SMTPResponseException):
        msg = exc.smtp_error.decode(errors="replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
        return f"{type(exc).__name__} {exc.smtp_code} {' '.join(msg.split())}"[:160]
    return f"{type(exc).__name__}: {exc}"[:160]


def send_email(to_addr: str, subject: str, body: str) -> str:
    """Returns 'sent', 'not sent: email not configured', or 'failed: <reason>'."""
    if not configured():
        log.warning("email not configured; would have sent %r to %s", subject, to_addr)
        return "not sent: email not configured"
    sender = os.environ["GMAIL_ADDRESS"].strip()
    msg = EmailMessage()
    msg["From"] = f"Paala Guard <{sender}>"
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)          # UTF-8, so Hindi and the other scripts arrive intact
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT_S) as smtp:
            smtp.login(sender, _password())
            smtp.send_message(msg)
        return "sent"
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("email to %s failed: %s", to_addr, reason(exc))
        return f"failed: {reason(exc)}"


def check(to_addr: str | None = None) -> None:
    print(f"GMAIL_ADDRESS: {os.environ.get('GMAIL_ADDRESS')!r}   GMAIL_APP_PASSWORD set: "
          f"{bool(os.environ.get('GMAIL_APP_PASSWORD'))}")
    if not configured():
        print("-> Put GMAIL_ADDRESS and GMAIL_APP_PASSWORD in simple/.env first.")
        return
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=TIMEOUT_S) as smtp:
            print("connect  OK")
            smtp.login(os.environ["GMAIL_ADDRESS"].strip(), _password())
            print("login    OK")
    except Exception as exc:  # noqa: BLE001 - this is a diagnostic
        print(f"FAILED: {reason(exc)}")
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            print("-> Use an APP password (16 letters), not your Gmail password, and turn on 2-Step Verification.")
        else:
            print("-> Port 465 may be blocked on this network (try a phone hotspot) or by an antivirus mail shield.")
        return
    if to_addr:
        print("send    ", send_email(to_addr, "Paala Guard: mail check", "Mail check from simple/mailer.py"))
    else:
        print("-> Setup works. Add --to you@example.com to send a test email.")


if __name__ == "__main__":
    check(sys.argv[sys.argv.index("--to") + 1] if "--to" in sys.argv else None)
