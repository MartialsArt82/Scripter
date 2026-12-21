import fcntl
import os
import sqlite3
import tempfile
from contextlib import contextmanager, closing
from pathlib import Path
from uuid import uuid4

from .db import MIGRATIONS, connect, upgrade_schema
from .erasure import erase_account
from .security import DUMMY, now


@contextmanager
def data_lock(settings, exclusive=False):
    settings.data.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(settings.data / ".server-lock", os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        mode = fcntl.LOCK_EX | fcntl.LOCK_NB if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(lock, mode)
        except BlockingIOError:
            raise RuntimeError("Stop the Scripter API before restoring its database") from None
        yield


def validate_snapshot(db, allow_legacy=False):
    expected = len(list(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")))
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version != expected and not (allow_legacy and 1 <= version < expected):
        raise ValueError("Incompatible snapshot schema")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Snapshot integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Snapshot has invalid references")
    required = {"accounts", "projects", "chapters", "sessions"}
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if not required <= tables:
        raise ValueError("Missing Scripter tables")


def snapshot_copy(source, destination, transform=None, allow_legacy=False):
    fd, filename = tempfile.mkstemp(prefix=".scripter-", dir=destination.parent)
    os.close(fd)
    temp = Path(filename)
    try:
        with closing(sqlite3.connect(temp)) as target:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            validate_snapshot(target, allow_legacy)
            if transform:
                target.execute("PRAGMA foreign_keys=ON")
                target.execute("PRAGMA secure_delete=ON")
                transform(target)
                target.commit()
                validate_snapshot(target)
        with temp.open("rb") as stream:
            os.fsync(stream.fileno())
        return temp
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def fsync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def backup(settings, destination):
    destination = Path(destination).absolute()
    if destination.exists() or destination.parent.resolve().is_relative_to(settings.data.resolve()):
        raise FileExistsError("Choose a new backup file outside the API data directory")
    with data_lock(settings):
        source = settings.database.resolve(strict=True)
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
            temp = snapshot_copy(db, destination)
        try:
            os.link(temp, destination)
            fsync_directory(destination.parent)
        finally:
            temp.unlink(missing_ok=True)


def quarantine(target, current_id, disabled_accounts, removed, deleted_projects, erasures, successors):
    legacy = target.execute("PRAGMA user_version").fetchone()[0] == 1
    upgrade_schema(target)
    restored_id = target.execute("SELECT id FROM server_identity WHERE singleton=1").fetchone()[0]
    if current_id and not legacy and current_id != restored_id:
        raise ValueError("Snapshot belongs to another Scripter server")
    for account, outcomes in erasures:
        for project, successor in outcomes:
            if successor:
                target.execute(
                    """INSERT OR IGNORE INTO accounts(id,email,name,password,disabled,recovery_locked)
                       SELECT ?,?,?,?,1,1 WHERE EXISTS (SELECT 1 FROM projects WHERE id=? AND owner=?)""",
                    (successor, successor + "@deleted.invalid", "Wiederhergestelltes Konto", DUMMY, project, account),
                )
        erase_account(target, account, outcomes)
    for successor, email, name, disabled in successors:
        target.execute(
            """UPDATE accounts SET email=?,name=?,disabled=? WHERE id=? AND email=?
               AND NOT EXISTS (SELECT 1 FROM accounts WHERE email=?)
               AND NOT EXISTS (SELECT 1 FROM account_erasures WHERE account=?)""",
            (email, name, disabled, successor, successor + "@deleted.invalid", email, successor),
        )
    target.execute(
        "UPDATE server_identity SET id=?,generation=?,restored_at=? WHERE singleton=1",
        (current_id or restored_id, str(uuid4()), now()),
    )
    for table in ("sessions", "account_tokens", "presence", "registration_pending", "invites", "rate"):
        target.execute("DELETE FROM " + table)
    target.execute("INSERT OR IGNORE INTO removed_members SELECT project,account FROM members")
    target.execute("DELETE FROM project_successors")
    target.executemany(
        """INSERT INTO accounts(id,email,name,password,verified,recovery_locked)
           SELECT ?,?,?,?,0,1 WHERE EXISTS (SELECT 1 FROM projects WHERE id=?)
           ON CONFLICT(email) DO NOTHING""",
        ((identifier, email, name, DUMMY, project) for project, identifier, email, name in removed),
    )
    target.executemany(
        """INSERT OR IGNORE INTO removed_members
           SELECT p.id,a.id FROM projects p JOIN accounts a ON a.email=? WHERE p.id=?""",
        ((email, project) for project, _, email, _ in removed),
    )
    target.execute("DELETE FROM members")
    target.execute("UPDATE accounts SET epoch=epoch+1,password=?,recovery_locked=1", (DUMMY,))
    target.executemany(
        """INSERT INTO accounts(id,email,name,password,verified,disabled,recovery_locked) VALUES(?,?,?,?,0,1,1)
           ON CONFLICT(email) DO UPDATE SET disabled=1""",
        ((identifier, email, name, DUMMY) for identifier, email, name in disabled_accounts),
    )
    target.execute("UPDATE projects SET recovery_locked=1")
    target.executemany("UPDATE projects SET lifecycle='deleted' WHERE id=?", ((project,) for project in deleted_projects))


def restore(settings, source, previous=None):
    source = Path(source).resolve(strict=True)
    if source == settings.database.resolve():
        raise ValueError("Specify a separate backup file")
    if source.stat().st_size > settings.database_limit:
        raise ValueError("Snapshot exceeds the configured database limit")
    with data_lock(settings, exclusive=True), closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        validate_snapshot(db, allow_legacy=True)
        current_id, disabled_accounts, removed, deleted_projects = None, [], [], []
        erasures, successors = [], []
        prior = None
        if settings.database.exists():
            if source.samefile(settings.database):
                raise ValueError("Specify a separate backup file")
            prior = Path(previous) if previous else source.parent / f"before-restore-{uuid4()}.sqlite3"
            prior = prior.absolute()
            if prior.exists() or prior.parent.resolve().is_relative_to(settings.data.resolve()):
                raise ValueError("Choose a new pre-restore file outside the API data directory")
            with closing(connect(settings)) as existing:
                current_version = existing.execute("PRAGMA user_version").fetchone()[0]
                if current_version >= 2:
                    current_id = existing.execute("SELECT id FROM server_identity WHERE singleton=1").fetchone()[0]
                    deleted_projects = [row[0] for row in existing.execute("SELECT id FROM projects WHERE lifecycle='deleted'")]
                    if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                        source_id = db.execute("SELECT id FROM server_identity WHERE singleton=1").fetchone()
                        if not source_id or current_id != source_id[0]:
                            raise ValueError("Snapshot belongs to another Scripter server")
                if current_version >= 3:
                    for row in existing.execute("SELECT account FROM account_erasures ORDER BY sequence"):
                        outcomes = [tuple(item) for item in existing.execute(
                            "SELECT project,successor FROM erased_account_projects WHERE account=?", (row[0],),
                        )]
                        erasures.append((row[0], outcomes))
                    successors = [tuple(row) for row in existing.execute(
                        """SELECT id,email,name,disabled FROM accounts WHERE id IN (
                           SELECT successor FROM erased_account_projects WHERE successor IS NOT NULL)
                           AND id NOT IN (SELECT account FROM account_erasures)"""
                    )]
                disabled_accounts = [tuple(row) for row in existing.execute("SELECT id,email,name FROM accounts WHERE disabled=1")]
                removed = [tuple(row) for row in existing.execute(
                    "SELECT r.project,a.id,a.email,a.name FROM removed_members r JOIN accounts a ON a.id=r.account")]
                saved = snapshot_copy(existing, prior, allow_legacy=True)
                try:
                    os.link(saved, prior)
                    fsync_directory(prior.parent)
                finally:
                    saved.unlink(missing_ok=True)
        temp = snapshot_copy(
            db, settings.database,
            transform=lambda target: quarantine(target, current_id, disabled_accounts, removed, deleted_projects, erasures, successors),
            allow_legacy=True,
        )
        try:
            if settings.database.exists():
                with closing(connect(settings)) as existing:
                    if existing.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
                        raise RuntimeError("Could not checkpoint the current database")
            for suffix in ("-wal", "-shm"):
                Path(str(settings.database) + suffix).unlink(missing_ok=True)
            os.replace(temp, settings.database)
            fsync_directory(settings.data)
        finally:
            temp.unlink(missing_ok=True)
        return prior
