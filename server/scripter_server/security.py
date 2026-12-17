import hashlib
import secrets
import smtplib
import ssl
import time
from contextlib import contextmanager
from email.message import EmailMessage
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException

from .db import transaction

PASSWORD = PasswordHasher(time_cost=3, memory_cost=19456, parallelism=1)
DUMMY = "$argon2id$v=19$m=19456,t=3,p=1$c2NyaXB0ZXJkdW1teXNhbHQ$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


def now():
    return int(time.time())


def uid():
    return str(uuid4())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def secret():
    return secrets.token_urlsafe(32)


def error(status, code):
    raise HTTPException(status, code)


def match_password(encoded, password):
    try:
        return PASSWORD.verify(encoded, password)
    except VerifyMismatchError:
        return False


def rate_limit(request, action, identity="", maximum=6, seconds=900, per_peer=60):
    settings = request.app.state.settings
    bucket = now() // seconds
    # Forwarded headers are intentionally ignored. Behind the proxy the peer budget
    # is shared. The independent identifier budget still applies across peers.
    peer = request.client.host if request.client else "unknown"
    limits = [(action + ":peer:" + peer, per_peer)]
    if identity:
        limits.append((action + ":account:" + identity, maximum))
    blocked = False
    with transaction(settings, write=True) as db:
        for key, limit in limits:
            count = db.execute(
                """INSERT INTO rate VALUES(?,?,1)
                ON CONFLICT(key) DO UPDATE SET count = CASE
                  WHEN bucket=excluded.bucket THEN min(count+1, 1000000) ELSE 1 END,
                  bucket=excluded.bucket RETURNING count""",
                (digest(key), bucket),
            ).fetchone()[0]
            blocked |= count > limit
    if blocked:
        error(429, "rate_limit")


def session_digest(request):
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or len(value) != 43 or not value.isascii():
        error(401, "session_required")
    return digest(value)


@contextmanager
def authorized(request, write=False):
    key = session_digest(request)
    with transaction(request.app.state.settings, write) as db:
        account = db.execute(
            """SELECT a.* FROM accounts a JOIN sessions s ON a.id=s.account
               WHERE s.digest=? AND s.expires>? AND a.verified=1 AND a.disabled=0""",
            (key, now()),
        ).fetchone()
        if account is None:
            error(401, "session_required")
        yield db, account


def issue_account_token(db, account, purpose, ttl):
    token = secret()
    db.execute(
        """INSERT INTO account_tokens VALUES(?,?,?,?)
           ON CONFLICT(account,purpose) DO UPDATE
           SET digest=excluded.digest, expires=excluded.expires""",
        (digest(token), account, purpose, now() + ttl),
    )
    return token


def account_token(db, token, purpose):
    row = db.execute(
        """SELECT a.* FROM accounts a JOIN account_tokens t ON t.account=a.id
           WHERE t.digest=? AND t.purpose=? AND t.expires>? AND a.disabled=0""",
        (digest(token), purpose, now()),
    ).fetchone()
    if not row:
        error(400, "invalid_or_expired_token")
    return row


def send_mail(settings, email, purpose, token):
    if not settings.smtp_host or not settings.smtp_from:
        raise OSError("SMTP is not configured")
    texts = {
        "verify": ("Scripter · E-Mail bestätigen", "Bestätige deine E-Mail-Adresse."),
        "reset": ("Scripter · Passwort zurücksetzen", "Setze dein Passwort zurück."),
    }
    subject, description = texts[purpose]
    mail = EmailMessage()
    mail["Subject"] = subject
    mail["From"] = settings.smtp_from
    mail["To"] = email
    mail.set_content(description + "\n\n" + settings.origin + "/account#" + purpose + "=" + token)
    context = ssl.create_default_context()
    if settings.smtp_implicit_tls:
        connection = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=8, context=context)
    else:
        connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=8)
    with connection as smtp:
        if not settings.smtp_implicit_tls:
            smtp.starttls(context=context)
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(mail)
