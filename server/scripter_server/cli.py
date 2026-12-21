import argparse
import getpass
import json
import sqlite3
import sys
from pathlib import Path

from email_validator import validate_email

from .accounts import replace_password
from .db import migrate, transaction
from .erasure import erase_account, erasure_plan
from .maintenance import backup, data_lock, restore
from .projects import add_invite
from .security import PASSWORD, now, uid
from .settings import Settings


def normalize_email(value):
    return validate_email(value, check_deliverability=False).normalized.casefold()


def password_prompt():
    first = getpass.getpass("Passwort: ")
    second = getpass.getpass("Wiederholen: ")
    if first != second or not 12 <= len(first) <= 256:
        raise ValueError("Passwörter müssen übereinstimmen und 12–256 Zeichen lang sein")
    return first


def arguments():
    parser = argparse.ArgumentParser(prog="scripter-server")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "list-users", "prune", "list-recovery-projects"):
        commands.add_parser(name)
    for name in ("backup", "restore"):
        command = commands.add_parser(name)
        command.add_argument("file", type=Path)
        if name == "restore":
            command.add_argument("--replace", action="store_true", required=True)
            command.add_argument("--previous", type=Path)
    create = commands.add_parser("create-user")
    create.add_argument("email")
    create.add_argument("name")
    create.add_argument("--verified", action="store_true")
    for name in ("verify-user", "disable-user", "enable-user", "reset-password", "revoke-sessions"):
        commands.add_parser(name).add_argument("email")
    commands.add_parser("preview-delete-user").add_argument("email")
    delete = commands.add_parser("delete-user")
    delete.add_argument("email")
    delete.add_argument("--confirm", required=True, metavar="PLAN")
    recover = commands.add_parser("recover-user")
    recover.add_argument("email")
    recover.add_argument("--confirm-email-ownership", action="store_true", required=True)
    review = commands.add_parser("release-project")
    review.add_argument("project")
    review.add_argument("--owner-email", required=True)
    review.add_argument("--confirm-title", required=True)
    invitation = commands.add_parser("invite-registration")
    invitation.add_argument("--email")
    invitation.add_argument("--hours", type=int, default=72, choices=range(1, 169))
    commands.add_parser("revoke-registration").add_argument("id")
    return parser.parse_args()


def administer(db, settings, args, password):
    command = args.command
    if command == "list-users":
        for account in db.execute("""SELECT id,email,name,verified,disabled,recovery_locked FROM accounts a
                                     WHERE NOT EXISTS (SELECT 1 FROM account_erasures e WHERE e.account=a.id) ORDER BY email"""):
            print(json.dumps(dict(account), ensure_ascii=False))
    elif command == "list-recovery-projects":
        for project in db.execute(
            """SELECT p.id,p.title,p.lifecycle,a.email AS owner FROM projects p
               JOIN accounts a ON a.id=p.owner WHERE p.recovery_locked=1 ORDER BY p.title"""):
            print(json.dumps(dict(project), ensure_ascii=False))
    elif command == "release-project":
        changed = db.execute(
            """UPDATE projects SET recovery_locked=0,lifecycle='archived' WHERE id=? AND title=?
               AND recovery_locked=1 AND lifecycle<>'deleted' AND owner IN (
                   SELECT id FROM accounts WHERE email=? AND disabled=0 AND verified=1 AND recovery_locked=0)""",
            (args.project, args.confirm_title, normalize_email(args.owner_email)),
        ).rowcount
        if not changed:
            raise ValueError("Projekt, Titel und bereits geprüftes Eigentümerkonto müssen übereinstimmen.")
    elif command == "create-user":
        display = args.name.strip()
        if not 1 <= len(display) <= 180:
            raise ValueError("Der Anzeigename muss 1–180 Zeichen lang sein")
        db.execute(
            "INSERT INTO accounts(id,email,name,password,verified) VALUES(?,?,?,?,?)",
            (uid(), normalize_email(args.email), display, PASSWORD.hash(password), args.verified),
        )
    elif command == "invite-registration":
        invitation = add_invite(db, None, normalize_email(args.email) if args.email else None,
                                None, args.hours, 1, settings.origin)
        print(json.dumps(invitation))
    elif command == "revoke-registration":
        if not db.execute("UPDATE invites SET revoked=1 WHERE project IS NULL AND id=?", (args.id,)).rowcount:
            raise ValueError("Einladung nicht gefunden")
        db.execute("DELETE FROM registration_pending WHERE invite=?", (args.id,))
    elif command == "prune":
        timestamp = now()
        for table in ("sessions", "account_tokens", "presence"):
            db.execute("DELETE FROM " + table + " WHERE expires<=?", (timestamp,))
        db.execute("DELETE FROM invites WHERE expires<?", (timestamp - 30 * 86400,))
        db.execute("DELETE FROM rate WHERE bucket<=?", (timestamp,))
        db.execute("DELETE FROM registration_pending WHERE expires<=?", (timestamp,))
        db.execute("DELETE FROM mutations WHERE created<?", (timestamp - 30 * 86400,))
    else:
        account = db.execute(
            """SELECT id,disabled,recovery_locked FROM accounts a WHERE email=?
               AND NOT EXISTS (SELECT 1 FROM account_erasures e WHERE e.account=a.id)""",
            (normalize_email(args.email),),
        ).fetchone()
        if account is None:
            raise ValueError("Konto nicht gefunden")
        identifier = account["id"]
        if command in ("preview-delete-user", "delete-user"):
            plan = erasure_plan(db, identifier)
            if command == "preview-delete-user":
                print(json.dumps(plan, ensure_ascii=False, indent=2))
                return
            if args.confirm != plan["confirmation"]:
                raise ValueError("Der Löschplan hat sich geändert. Erstelle eine neue Vorschau.")
            if any(item["successor"] and not item["eligible"] for item in plan["projects"]):
                raise ValueError("Ein weiterer Eigentümer ist gesperrt. Prüfe den Löschplan.")
            erase_account(db, identifier, [(item["id"], item["successor"]) for item in plan["projects"]])
        elif command == "verify-user":
            replace_password(db, identifier, password)
            db.execute("UPDATE accounts SET verified=1 WHERE id=?", (identifier,))
            db.execute("DELETE FROM account_tokens WHERE account=? AND purpose='verify'", (identifier,))
        elif command == "recover-user":
            if not account["recovery_locked"] or account["disabled"]:
                raise ValueError("Das wiederhergestellte Konto ist bereits geprüft oder weiterhin gesperrt.")
            replace_password(db, identifier, password)
            db.execute("UPDATE accounts SET recovery_locked=0,verified=1 WHERE id=?", (identifier,))
        elif command == "reset-password":
            replace_password(db, identifier, password)
        else:
            db.execute("UPDATE accounts SET epoch=epoch+1 WHERE id=?", (identifier,))
            db.execute("DELETE FROM sessions WHERE account=?", (identifier,))
            if command in ("disable-user", "enable-user"):
                db.execute("UPDATE accounts SET disabled=? WHERE id=?", (command == "disable-user", identifier))
                db.execute("DELETE FROM account_tokens WHERE account=?", (identifier,))


def main():
    args = arguments()
    settings = Settings.from_env()
    try:
        if args.command == "restore":
            previous = restore(settings, args.file, args.previous)
            if previous:
                print("Vorheriger Stand:", previous)
            print("Wiederhergestellte Konten und Projekte warten auf administrative Prüfung.")
        elif args.command == "backup":
            backup(settings, args.file)
        else:
            password = password_prompt() if args.command in ("create-user", "verify-user", "reset-password", "recover-user") else None
            with data_lock(settings):
                migrate(settings)
                if args.command != "init":
                    with transaction(settings, write=args.command not in (
                        "list-users", "list-recovery-projects", "preview-delete-user",
                    )) as db:
                        administer(db, settings, args, password)
    except sqlite3.IntegrityError:
        print("Das Konto oder die Beziehung existiert bereits.", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError, FileExistsError, FileNotFoundError) as failure:
        print(str(failure), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
