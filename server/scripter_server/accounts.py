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
        """SELECT * FROM invites WHERE digest=? AND expires>? AND revoked=0
           AND uses_left>0 AND (email IS NULL OR email=?)""",
        (digest(token), now(), email),
    ).fetchone() if token else None
    if not row:
        error(400, "invalid_or_expired_invitation")
    return row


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
        if data.invitation:
            invite = valid_invite(db, data.invitation, email)
        elif not settings.public_registration:
            error(400, "invitation_required")
        else:
            invite = None
        existing = db.execute("SELECT id FROM accounts WHERE email=?", (email,)).fetchone()
        if existing:
            return {"status": "accepted"}
        if db.execute("SELECT count(*) FROM accounts").fetchone()[0] >= 1000:
            error(429, "account_quota")
        account = uid()
        db.execute(
            "INSERT INTO accounts(id,email,name,password) VALUES(?,?,?,?)",
            (account, email, data.name, PASSWORD.hash(data.password)),
        )
        if invite and invite["project"] is None:
            db.execute("UPDATE invites SET uses_left=uses_left-1 WHERE id=?", (invite["id"],))
        if invite and invite["project"] is not None:
            if invite["registrations"] >= invite["uses_left"]:
                error(400, "invalid_or_expired_invitation")
            db.execute("UPDATE invites SET registrations=registrations+1 WHERE id=?", (invite["id"],))
        token = issue_account_token(db, account, "verify", 86400)
    # A project invitation still needs explicit acceptance after login.
    deliver(request, tasks, email, "verify", token)
    return {"status": "accepted"}


@router.post("/verify")
def verify(data: models.TokenInput, request: Request):
    rate_limit(request, "verify")
    with transaction(request.app.state.settings, write=True) as db:
        account = account_token(db, data.token, "verify")
        db.execute("UPDATE accounts SET verified=1 WHERE id=?", (account["id"],))
        db.execute("DELETE FROM account_tokens WHERE digest=?", (digest(data.token),))
    return {"status": "verified"}


def send_account_token(data, request, tasks, purpose):
    email = str(data.email).casefold()
    rate_limit(request, purpose + "-mail", email, maximum=3)
    with transaction(request.app.state.settings, write=True) as db:
        account = db.execute("SELECT * FROM accounts WHERE email=? AND disabled=0", (email,)).fetchone()
        eligible = account and (account["verified"] == (purpose == "reset"))
        if eligible:
            token = issue_account_token(db, account["id"], purpose, 3600 if purpose == "reset" else 86400)
    if eligible:
        deliver(request, tasks, email, purpose, token)
    return {"status": "accepted"}


@router.post("/verify/request", status_code=202)
def resend(data: models.EmailInput, request: Request, tasks: BackgroundTasks):
    return send_account_token(data, request, tasks, "verify")


@router.post("/reset/request", status_code=202)
def request_reset(data: models.EmailInput, request: Request, tasks: BackgroundTasks):
    return send_account_token(data, request, tasks, "reset")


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
    valid = match_password(account["password"] if account else DUMMY, data.password)
    if not valid or not account or not account["verified"] or account["disabled"]:
        error(401, "invalid_credentials")
    token, expires = secret(), now() + 30 * 86400
    with transaction(settings, write=True) as db:
        latest = db.execute("SELECT * FROM accounts WHERE id=?", (account["id"],)).fetchone()
        if latest["epoch"] != account["epoch"] or latest["disabled"] or not latest["verified"]:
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
