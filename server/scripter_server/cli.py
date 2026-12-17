import argparse
import getpass
import json
import sqlite3
import sys
from pathlib import Path

from email_validator import validate_email

from .accounts import replace_password
from .db import migrate, transaction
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
    for name in ("init", "list-users", "prune"):
        commands.add_parser(name)
    for name in ("backup", "restore"):
        command = commands.add_parser(name)
        command.add_argument("file", type=Path)
        if name == "restore":
            command.add_argument("--replace", action="store_true", required=True)
    create = commands.add_parser("create-user")
    create.add_argument("email")
    create.add_argument("name")
    create.add_argument("--verified", action="store_true")
    for name in ("verify-user", "disable-user", "enable-user", "reset-password", "revoke-sessions"):
        commands.add_parser(name).add_argument("email")
    invitation = commands.add_parser("invite-registration")
    invitation.add_argument("--email")
    invitation.add_argument("--hours", type=int, default=72, choices=range(1, 169))
    commands.add_parser("revoke-registration").add_argument("id")
    return parser.parse_args()


def administer(db, settings, args, password):
    command = args.command
    if command == "list-users":
        for account in db.execute("SELECT id,email,name,verified,disabled FROM accounts ORDER BY email"):
            print(json.dumps(dict(account), ensure_ascii=False))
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
    elif command == "prune":
        timestamp = now()
        for table in ("sessions", "account_tokens", "presence"):
            db.execute("DELETE FROM " + table + " WHERE expires<=?", (timestamp,))
        db.execute("DELETE FROM invites WHERE expires<?", (timestamp - 30 * 86400,))
        db.execute("DELETE FROM rate WHERE bucket<?", (timestamp // 900 - 2,))
        db.execute("DELETE FROM mutations WHERE created<?", (timestamp - 30 * 86400,))
    else:
        account = db.execute("SELECT id FROM accounts WHERE email=?", (normalize_email(args.email),)).fetchone()
        if account is None:
            raise ValueError("Konto nicht gefunden")
        identifier = account["id"]
        if command == "verify-user":
            db.execute("UPDATE accounts SET verified=1 WHERE id=?", (identifier,))
            db.execute("DELETE FROM account_tokens WHERE account=? AND purpose='verify'", (identifier,))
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
            restore(settings, args.file)
        elif args.command == "backup":
            backup(settings, args.file)
        else:
            password = password_prompt() if args.command in ("create-user", "reset-password") else None
            with data_lock(settings):
                migrate(settings)
                if args.command != "init":
                    with transaction(settings, write=args.command != "list-users") as db:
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
