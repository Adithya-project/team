"""
app/emailer.py — outgoing email (welcome emails, site/file share invites).

Uses Flask-Mail configured for Gmail SMTP with an app password. If mail
isn't configured, every send_* function logs a warning and returns False
instead of raising — sending mail is a nice-to-have, it should never break
a signup or a share action.

IMPORTANT: actual sending happens in a background thread with a hard
socket timeout. Some hosts (e.g. Render's free tier) silently block or
hang on certain SMTP ports instead of refusing the connection outright —
without a timeout, that hang blocks the whole web worker until gunicorn
kills it, turning an email hiccup into a 500 for the user. Sending async
means the HTTP response never waits on the SMTP round-trip at all.

Setup (Gmail):
  1. Turn on 2-Step Verification on the Gmail account you want to send from.
  2. Create an App Password: https://myaccount.google.com/apppasswords
     (choose "Mail" as the app). Google gives you a 16-character password.
  3. In .env, set:
       MAIL_USERNAME=youraddress@gmail.com
       MAIL_PASSWORD=<the 16-char app password, no spaces>
       MAIL_DEFAULT_SENDER=youraddress@gmail.com
"""

from __future__ import annotations

import logging
import os
import socket
import threading

from flask import current_app
from flask_mail import Message

log = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 10


def _mail_configured() -> bool:
    return bool(
        current_app.config.get("MAIL_USERNAME")
        and current_app.config.get("MAIL_PASSWORD")
    )


def _send_in_background(app, to, subject, body, attachment_path, attachment_name):
    """Runs in a separate thread. Has its own app context (Flask's app
    context isn't thread-local-safe to just reuse from the request)."""
    with app.app_context():
        from app import mail  # local import avoids circular import at app init

        # Cap how long any socket operation (connect/login/send) can block.
        # Without this, a host that silently drops packets (rather than
        # refusing the connection) can hang forever.
        old_timeout = socket.getdefaulttimeout()
        socket.setdefaulttimeout(SMTP_TIMEOUT_SECONDS)

        # Force IPv4-only DNS resolution for this thread's socket calls.
        # Some hosts (Render's free tier observed to do this) have no
        # outbound IPv6 route, but smtp.gmail.com resolves to both an IPv4
        # and an IPv6 address — Python tries the IPv6 one first by default
        # and gets an immediate "Network is unreachable" instead of falling
        # through, because create_connection re-raises the *first* error.
        # Monkeypatching getaddrinfo to only return IPv4 results sidesteps
        # this entirely, and is scoped to just this send.
        old_getaddrinfo = socket.getaddrinfo

        def _ipv4_only_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
            return old_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

        socket.getaddrinfo = _ipv4_only_getaddrinfo
        try:
            msg = Message(subject=subject, recipients=[to], body=body)
            if attachment_path:
                import mimetypes
                content_type = mimetypes.guess_type(attachment_path)[0] or "application/octet-stream"
                with open(attachment_path, "rb") as f:
                    msg.attach(
                        filename=attachment_name or os.path.basename(attachment_path),
                        content_type=content_type,
                        data=f.read(),
                    )
            mail.send(msg)
            log.info("Email sent to %s: %r", to, subject)
        except Exception:
            log.exception("Failed to send email to %s", to)
        finally:
            socket.setdefaulttimeout(old_timeout)
            socket.getaddrinfo = old_getaddrinfo


def send_email(
    to: str,
    subject: str,
    body: str,
    attachment_path: str | None = None,
    attachment_name: str | None = None,
) -> bool:
    """Queues a plain-text email to be sent in the background, optionally
    with one file attached. Returns True if it was queued, False if it
    couldn't be (no recipient, or mail isn't configured) — this is NOT a
    guarantee of delivery, since sending happens asynchronously. Check the
    server log for actual send success/failure. Never raises — callers
    shouldn't have to wrap this in try/except."""
    if not to:
        return False
    if not _mail_configured():
        log.warning(
            "Email not sent (MAIL_USERNAME/MAIL_PASSWORD not set in .env): "
            "to=%s subject=%r",
            to, subject,
        )
        return False

    app = current_app._get_current_object()
    thread = threading.Thread(
        target=_send_in_background,
        args=(app, to, subject, body, attachment_path, attachment_name),
        daemon=True,
    )
    thread.start()
    return True


def send_welcome_email(user) -> bool:
    subject = "Welcome to TeamSpace"
    body = (
        f"Hi {user.name},\n\n"
        "Your TeamSpace account has been created. You can now log in, "
        "create sites, and start sharing files with your team.\n\n"
        "— TeamSpace"
    )
    return send_email(user.email, subject, body)


def send_invite_email(
    to_email: str,
    *,
    site_name: str,
    role: str,
    inviter_name: str,
    file_name: str | None = None,
    attachment_path: str | None = None,
) -> bool:
    subject = f"You've been added to {site_name} on TeamSpace"
    if file_name:
        body = (
            f"Hi,\n\n"
            f"{inviter_name} gave you {role} access to \"{file_name}\" "
            f"in the {site_name} site on TeamSpace.\n\n"
            + ("The file is attached.\n\n" if attachment_path else "Log in to TeamSpace to view it.\n\n")
            + "— TeamSpace"
        )
    else:
        body = (
            f"Hi,\n\n"
            f"{inviter_name} added you to the {site_name} site on TeamSpace "
            f"as {role}.\n\n"
            "Log in to TeamSpace to check it out.\n\n"
            "— TeamSpace"
        )
    return send_email(
        to_email, subject, body,
        attachment_path=attachment_path, attachment_name=file_name,
    )
