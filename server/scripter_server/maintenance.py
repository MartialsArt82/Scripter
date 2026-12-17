import fcntl
import os
import sqlite3
import tempfile
from contextlib import contextmanager, closing
from pathlib import Path

from .db import MIGRATIONS, connect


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


def validate_snapshot(db):
    expected = len(list(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")))
    if db.execute("PRAGMA user_version").fetchone()[0] != expected:
        raise ValueError("Incompatible snapshot schema")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Snapshot integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Snapshot has invalid references")
    required = {"accounts", "projects", "chapters", "sessions"}
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if not required <= tables:
        raise ValueError("Missing Scripter tables")


def snapshot_copy(source, destination, invalidate=False):
    fd, filename = tempfile.mkstemp(prefix=".scripter-", dir=destination.parent)
    os.close(fd)
    temp = Path(filename)
    try:
        with closing(sqlite3.connect(temp)) as target:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            validate_snapshot(target)
            if invalidate:
                for table in ("sessions", "account_tokens", "presence"):
                    target.execute("DELETE FROM " + table)
                target.execute("UPDATE invites SET revoked=1")
                target.execute("UPDATE accounts SET epoch=epoch+1")
                target.commit()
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
    if destination.exists() or destination == settings.database.absolute():
        raise FileExistsError("Choose a new backup file")
    with data_lock(settings), closing(connect(settings)) as db:
        temp = snapshot_copy(db, destination)
        try:
            os.link(temp, destination)
            fsync_directory(destination.parent)
        finally:
            temp.unlink(missing_ok=True)


def restore(settings, source):
    source = Path(source).resolve(strict=True)
    if source == settings.database.resolve():
        raise ValueError("Specify a separate backup file")
    if source.stat().st_size > settings.database_limit:
        raise ValueError("Snapshot exceeds the configured database limit")
    with data_lock(settings, exclusive=True), closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        validate_snapshot(db)
        temp = snapshot_copy(db, settings.database, invalidate=True)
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
