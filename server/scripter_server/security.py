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
    timestamp = now()
    # Only the socket peer is used. Node64 clients share its peer budget.
    peer = request.client.host if request.client else "unknown"
    global_budget = settings.rate_global_limit
    peer_budget = per_peer * settings.rate_peer_multiplier
    blocked = False
    with transaction(settings, write=True) as db:
        # Cleanup is indexed and performed on requests; cardinality has a separate hard bound.
        db.execute("DELETE FROM rate WHERE bucket<=?", (timestamp,))
        limits = [
            ("global", timestamp - timestamp % settings.rate_window, settings.rate_window, global_budget),
            (action + ":peer:" + peer, timestamp - timestamp % seconds, seconds, peer_budget),
        ]
        if identity:
            limits.append((action + ":account:" + identity, timestamp - timestamp % seconds, seconds, maximum))
        for key, start, duration, limit in limits:
            hashed = digest(key)
            row = db.execute("SELECT count,bucket FROM rate WHERE key=?", (hashed,)).fetchone()
            if row:
                if row["count"] >= limit:
                    blocked = True
                    break
                db.execute("UPDATE rate SET count=count+1 WHERE key=?", (hashed,))
            else:
                count = db.execute("SELECT count(*) FROM rate").fetchone()[0]
                if count >= settings.rate_row_limit:
                    blocked = True
                    break
                db.execute("INSERT INTO rate VALUES(?,?,1)", (hashed, start + duration))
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
               WHERE s.digest=? AND s.expires>? AND a.verified=1 AND a.disabled=0 AND a.recovery_locked=0""",
            (key, now()),
        ).fetchone()
        if account is None:
            error(401, "session_required")
        path = request.scope["path"]
        if write and (path == "/v1/projects" or path.startswith("/v1/projects/") or path == "/v1/invites/accept"):
            require_generation(request, db)
        yield db, account


def identity(db):
    value = db.execute("SELECT id,generation,restored_at FROM server_identity WHERE singleton=1").fetchone()
    return dict(value)


def require_generation(request, db):
    server = identity(db)
    supplied = request.headers.get("x-scripter-generation")
    if not supplied:
        error(428, {"code": "generation_required", **server})
    if supplied != server["generation"]:
        error(409, {"code": "generation_changed", **server})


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
           WHERE t.digest=? AND t.purpose=? AND t.expires>? AND a.disabled=0 AND a.recovery_locked=0""",
        (digest(token), purpose, now()),
    ).fetchone()
    if not row:
        error(400, "invalid_or_expired_token")
    return row


def send_mail(settings, email, purpose, token, invitation=None):
    if not settings.smtp_host or not settings.smtp_from:
        raise OSError("SMTP is not configured")
    texts = {
        "verify": ("Scripter · E-Mail bestätigen", "Bestätige deine E-Mail-Adresse und lege dein Passwort fest."),
        "verify-code": ("Scripter · Registrierungscode",
                        "Gib diesen Code in Scripter unter „Registrierung abschließen“ ein:"),
        "reset": ("Scripter · Passwort zurücksetzen", "Setze dein Passwort zurück."),
        "invite": ("Scripter · Einladung zu einem Projekt", "Öffne den folgenden Link, um die Einladung anzunehmen."),
    }
    subject, description = texts[purpose]
    mail = EmailMessage()
    mail["Subject"] = subject
    mail["From"] = settings.smtp_from
    mail["To"] = email
    if purpose == "invite":
        name, sender, project = invitation
        mail.set_content(f"{name} ({sender}) hat dich zum Projekt „{project}“ eingeladen.\n\n"
                         f"{description}\n\n{token}\n")
    elif purpose == "verify-code":
        mail.set_content(f"{description}\n\n{token}\n\n"
                         "Der Code ist einmalig und bis zu eine Stunde gültig. "
                         "Falls du dich nicht registriert hast, kannst du diese E-Mail ignorieren.")
    else:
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
