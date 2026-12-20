import logging

from fastapi import APIRouter, BackgroundTasks, Request

from . import models
from .db import transaction
from .security import (
    DUMMY, PASSWORD, account_token, authorized, digest, error, issue_account_token,
    match_password, now, rate_limit, secret, session_digest, uid,
)

router = APIRouter(prefix="/v1/auth")


def valid_invite(db, token, email):
    row = db.execute(
        """SELECT i.* FROM invites i LEFT JOIN projects p ON p.id=i.project
           WHERE i.digest=? AND i.expires>? AND i.revoked=0 AND i.uses_left>0
           AND (i.email IS NULL OR i.email=?)
           AND (i.project IS NULL OR (p.recovery_locked=0 AND p.lifecycle='active'))""",
        (digest(token), now(), email),
    ).fetchone() if token else None
    if not row:
        error(400, "invalid_or_expired_invitation")
    return row


def invite_capacity(db, invite, email):
    held = db.execute(
        "SELECT count(*) FROM registration_pending WHERE invite=? AND expires>? AND email<>?",
        (invite["id"], now(), email),
    ).fetchone()[0]
    if held >= invite["uses_left"]:
        error(400, "invalid_or_expired_invitation")


def deliver(request, tasks, email, purpose, token):
    settings, mailer = request.app.state.settings, request.app.state.mailer

    def send():
        try:
            mailer(settings, email, purpose, token)
        except Exception:
            logging.getLogger("scripter").error("SMTP delivery failed")

    tasks.add_task(send)


@router.post("/register", status_code=202)
def register(data: models.Registration, request: Request, tasks: BackgroundTasks):
    email = str(data.email).casefold()
    rate_limit(request, "register", email, maximum=3)
    settings = request.app.state.settings
    with transaction(settings, write=True) as db:
        db.execute("DELETE FROM registration_pending WHERE expires<=?", (now(),))
        invite = valid_invite(db, data.invitation, email) if data.invitation else None
        if not invite and not settings.public_registration:
            error(400, "invitation_required")
        existing = db.execute("SELECT id,verified,disabled,recovery_locked FROM accounts WHERE email=?", (email,)).fetchone()
        if existing and (existing["verified"] or existing["disabled"] or existing["recovery_locked"]):
            return {"status": "accepted"}
        pending = db.execute("SELECT * FROM registration_pending WHERE email=?", (email,)).fetchone()
        invite_id = invite["id"] if invite else None
        if pending and pending["invite"] != invite_id:
            return {"status": "accepted"}
        if invite:
            invite_capacity(db, invite, email)
        if not pending and db.execute("SELECT count(*) FROM registration_pending").fetchone()[0] >= 1000:
            error(429, "registration_quota")
        token = secret()
        if pending:
            db.execute("UPDATE registration_pending SET digest=? WHERE email=?", (digest(token), email))
        else:
            expires = min(now() + 1800, invite["expires"]) if invite else now() + 1800
            db.execute("INSERT INTO registration_pending VALUES(?,?,?,?,?,NULL)",
                       (email, digest(token), data.name, invite_id, expires))
    deliver(request, tasks, email, "verify", token)
    return {"status": "accepted"}


@router.post("/verify")
def verify(data: models.RegistrationFinish, request: Request):
    rate_limit(request, "verify")
    settings = request.app.state.settings
    with transaction(settings, write=True) as db:
        pending = db.execute(
            "SELECT * FROM registration_pending WHERE digest=? AND expires>? AND account IS NULL",
            (digest(data.token), now()),
        ).fetchone()
        if not pending or data.email is not None and pending["email"] != str(data.email).casefold():
            error(400, "invalid_or_expired_token")
        invite = None
        if pending["invite"]:
            invite = db.execute(
                """SELECT i.* FROM invites i LEFT JOIN projects p ON p.id=i.project
                   WHERE i.id=? AND i.revoked=0 AND i.expires>? AND i.uses_left>0
                   AND (i.email IS NULL OR i.email=?)
                   AND (i.project IS NULL OR (p.recovery_locked=0 AND p.lifecycle='active'))""",
                (pending["invite"], now(), pending["email"]),
            ).fetchone()
            if not invite:
                error(400, "invalid_or_expired_invitation")
            invite_capacity(db, invite, pending["email"])
        elif not settings.public_registration:
            error(400, "invitation_required")

        existing = db.execute("SELECT * FROM accounts WHERE email=?", (pending["email"],)).fetchone()
        if existing and (existing["verified"] or existing["disabled"] or existing["recovery_locked"]):
            error(400, "invalid_or_expired_token")
        if not existing and db.execute("SELECT count(*) FROM accounts").fetchone()[0] >= 1000:
            error(429, "account_quota")
        name, password_hash = data.name or pending["name"], PASSWORD.hash(data.password)
        if existing:
            account = existing["id"]
            db.execute("UPDATE accounts SET name=?,password=?,verified=1,epoch=epoch+1 WHERE id=?", (name, password_hash, account))
            db.execute("DELETE FROM sessions WHERE account=?", (account,))
        else:
            account = uid()
            db.execute("INSERT INTO accounts(id,email,name,password,verified) VALUES(?,?,?,?,1)",
                       (account, pending["email"], name, password_hash))

        if invite and invite["project"] is not None:
            # Keep the seat until consent is explicit, never beyond the original invitation.
            db.execute("UPDATE registration_pending SET account=?,digest=?,expires=? WHERE email=?",
                       (account, digest(secret()), min(invite["expires"], now() + 86400), pending["email"]))
        else:
            if invite:
                db.execute("UPDATE invites SET uses_left=uses_left-1 WHERE id=?", (invite["id"],))
            db.execute("DELETE FROM registration_pending WHERE email=?", (pending["email"],))
    return {"status": "verified"}


@router.post("/verify/request", status_code=202)
def resend(data: models.EmailInput, request: Request, tasks: BackgroundTasks):
    email = str(data.email).casefold()
    rate_limit(request, "verify-mail", email, maximum=3)
    with transaction(request.app.state.settings, write=True) as db:
        pending = db.execute(
            "SELECT 1 FROM registration_pending WHERE email=? AND expires>? AND account IS NULL",
            (email, now()),
        ).fetchone()
        if pending:
            token = secret()
            db.execute("UPDATE registration_pending SET digest=? WHERE email=?", (digest(token), email))
    if pending:
        deliver(request, tasks, email, "verify", token)
    return {"status": "accepted"}


@router.post("/reset/request", status_code=202)
def request_reset(data: models.EmailInput, request: Request, tasks: BackgroundTasks):
    email = str(data.email).casefold()
    rate_limit(request, "reset-mail", email, maximum=3)
    with transaction(request.app.state.settings, write=True) as db:
        account = db.execute(
            "SELECT id FROM accounts WHERE email=? AND disabled=0 AND verified=1 AND recovery_locked=0", (email,),
        ).fetchone()
        if account:
            token = issue_account_token(db, account["id"], "reset", 3600)
    if account:
        deliver(request, tasks, email, "reset", token)
    return {"status": "accepted"}


def replace_password(db, account, password):
    db.execute("UPDATE accounts SET password=?, epoch=epoch+1 WHERE id=?", (PASSWORD.hash(password), account))
    db.execute("DELETE FROM sessions WHERE account=?", (account,))
    db.execute("DELETE FROM account_tokens WHERE account=? AND purpose='reset'", (account,))


@router.post("/reset")
def reset_password(data: models.Reset, request: Request):
    rate_limit(request, "reset")
    with transaction(request.app.state.settings, write=True) as db:
        account = account_token(db, data.token, "reset")["id"]
        replace_password(db, account, data.password)
    return {"status": "changed"}


@router.post("/login")
def login(data: models.Login, request: Request):
    email = str(data.email).casefold()
    rate_limit(request, "login", email)
    settings = request.app.state.settings
    with transaction(settings) as db:
        account = db.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()
    eligible = account and account["verified"] and not account["disabled"] and not account["recovery_locked"]
    valid = match_password(account["password"] if eligible else DUMMY, data.password)
    if not valid or not account or not account["verified"] or account["disabled"] or account["recovery_locked"]:
        error(401, "invalid_credentials")
    token, expires = secret(), now() + 30 * 86400
    with transaction(settings, write=True) as db:
        latest = db.execute("SELECT * FROM accounts WHERE id=?", (account["id"],)).fetchone()
        if latest["epoch"] != account["epoch"] or latest["disabled"] or not latest["verified"] or latest["recovery_locked"]:
            error(401, "invalid_credentials")
        db.execute("DELETE FROM sessions WHERE account=? AND expires<=?", (account["id"], now()))
        db.execute(
            """DELETE FROM sessions WHERE digest IN
               (SELECT digest FROM sessions WHERE account=? ORDER BY expires DESC LIMIT -1 OFFSET 19)""",
            (account["id"],),
        )
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), account["id"], expires))
    return {"token": token, "expires": expires, "id": account["id"], "name": account["name"]}


@router.get("/me")
def me(request: Request):
    with authorized(request) as (_, account):
        return {key: account[key] for key in ("id", "email", "name")}


@router.post("/logout")
def logout(request: Request):
    with authorized(request, write=True) as (db, _):
        db.execute("DELETE FROM sessions WHERE digest=?", (session_digest(request),))
    return {"status": "revoked"}


@router.post("/logout/all")
def logout_all(request: Request):
    with authorized(request, write=True) as (db, account):
        db.execute("UPDATE accounts SET epoch=epoch+1 WHERE id=?", (account["id"],))
        db.execute("DELETE FROM sessions WHERE account=?", (account["id"],))
    return {"status": "revoked"}


@router.post("/password")
def change_password(data: models.PasswordChange, request: Request):
    with authorized(request) as (_, account):
        identifier = account["id"]
    rate_limit(request, "password-change", identifier)
    with authorized(request, write=True) as (db, account):
        if not match_password(account["password"], data.current):
            error(401, "invalid_credentials")
        replace_password(db, account["id"], data.password)
    return {"status": "changed"}
