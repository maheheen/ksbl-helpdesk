"""Sending email (password-reset links) through any SMTP server, e.g. Gmail with an app password.

Without SMTP settings nothing is sent. Only when the site runs on localhost (a developer's laptop) is the message
written to the server log, so the reset flow can be tried; on a real deployment the link is never logged.
"""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from urllib.parse import urlsplit

from .config import PUBLIC_URL, SMTP_FROM, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER

log = logging.getLogger("helpdesk.mail")


def configured() -> bool:
    return bool(SMTP_HOST and SMTP_FROM)


def is_local() -> bool:
    return urlsplit(PUBLIC_URL).hostname in ("localhost", "127.0.0.1", "::1")


def send(to: str, subject: str, body: str) -> None:
    """Send a plain-text email. Errors are logged, never shown to the visitor (the reply must not reveal
    whether an account exists)."""
    if not configured():
        if is_local():      # developer's own laptop: show the message so the reset flow can be tried
            log.warning("SMTP not configured; email to %s NOT sent (local mode). Subject: %s\n%s", to, subject, body)
        else:               # a real deployment: never write reset links into logs other people may read
            log.error("SMTP not configured; email to %s NOT sent. Set SMTP_* to send password-reset emails.", to)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = SMTP_FROM, to, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as s:
            s.starttls(context=ssl.create_default_context())       # always encrypted, certificate checked
            if SMTP_USER:
                s.login(SMTP_USER, SMTP_PASSWORD)
            s.send_message(msg)
    except Exception as e:
        log.error("could not send email to %s: %s", to, str(e)[:200])
