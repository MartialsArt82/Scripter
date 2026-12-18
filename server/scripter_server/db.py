import sqlite3
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = Path(__file__).with_name("migrations")


class Connection(sqlite3.Connection):
    writable = False


def connect(settings):
    db = sqlite3.connect(settings.database, isolation_level=None, timeout=5, factory=Connection)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA max_page_count=" + str(settings.database_limit // db.execute("PRAGMA page_size").fetchone()[0]))
    return db


def migrate(settings):
    settings.data.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = connect(settings)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA journal_size_limit=8388608")
        upgrade_schema(db)
    finally:
        db.close()


def upgrade_schema(db):
    files = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
    db.execute("BEGIN IMMEDIATE")
    current = db.execute("PRAGMA user_version").fetchone()[0]
    if current > len(files):
        raise RuntimeError("Database schema is newer than this server")
    for version, migration in enumerate(files, 1):
        if version > current:
            statement = ""
            for line in migration.read_text().splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            if statement.strip():
                raise RuntimeError(f"Incomplete migration: {migration.name}")
            db.execute(f"PRAGMA user_version={version}")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Database foreign key check failed")
    db.commit()


@contextmanager
def transaction(settings, write=False):
    db = connect(settings)
    try:
        db.writable = write
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
