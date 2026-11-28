"""The SQLite database of the app: where it is, how its schema changes, how it is copied.

Nothing here runs until APP_DB_PATH is set: an app without data has no database.
The schema changes only through the files in app/migrations (NNNN_name.sql), applied once and
in name order when the app starts. A file that has been merged is never edited: a correction
is a new file. Decision and reasons: docs/adr/0002-dati-sqlite-e-migrazioni.md.

    python -m app.db migrate          apply the migrations not applied yet
    python -m app.db backup FILE      consistent copy of the database, also while the app runs
"""

import logging
import re
import sqlite3
import sys
from pathlib import Path

from app import settings
from app.observability import configure_logging

DB_ENV = "APP_DB_PATH"
MIGRATIONS = Path(__file__).resolve().parent / "migrations"
MIGRATION_NAME = re.compile(r"\d{4}_[a-z0-9_]+\.sql")
log = logging.getLogger("app.db")


def database_path() -> str:
    """Path of the database file ('' = the app has no database)."""
    return settings.get(DB_ENV)


def connect(path: str) -> sqlite3.Connection:
    """A connection with rows readable by column name and foreign keys enforced."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _applied(conn: sqlite3.Connection) -> set[str]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    return {str(row["name"]) for row in conn.execute("SELECT name FROM schema_migrations")}


def pending(path: str, migrations: Path | None = None) -> list[Path]:
    """The migration files not applied yet, in the order they must run."""
    files = sorted((migrations or MIGRATIONS).glob("*.sql"))
    for file in files:
        if not MIGRATION_NAME.fullmatch(file.name):
            raise ValueError(f"migration name must be NNNN_name.sql: {file.name}")
    conn = connect(path)
    try:
        done = _applied(conn)
    finally:
        conn.close()
    return [file for file in files if file.name not in done]


def migrate(path: str, migrations: Path | None = None) -> list[str]:
    """Apply the pending migrations; each one is written together with its record, or not at
    all. Returns the names applied."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    todo = pending(path, migrations)
    conn = connect(path)
    try:
        for file in todo:
            try:
                conn.executescript("BEGIN;\n" + file.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (?)", (file.name,))
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                raise
            log.info("migration applied", extra={"fields": {"migration": file.name}})
    finally:
        conn.close()
    return [file.name for file in todo]


def problem(path: str, migrations: Path | None = None) -> str:
    """Why the database cannot serve requests ('' = it can, or the app has none)."""
    if not path:
        return ""
    try:
        return "migrations pending" if pending(path, migrations) else ""
    except sqlite3.Error:
        return "database unreachable"


def backup(path: str, destination: str) -> None:
    """Copy the database to `destination` with SQLite's own backup: a consistent file even
    while the app is writing."""
    source = connect(path)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def main(argv: list[str]) -> int:
    configure_logging()
    path = database_path()
    if not path:
        log.error("%s is not set: the app has no database", DB_ENV)
        return 1
    if argv == ["migrate"]:
        log.info("migrations done", extra={"fields": {"applied": migrate(path)}})
        return 0
    if len(argv) == 2 and argv[0] == "backup":
        backup(path, argv[1])
        log.info("backup written", extra={"fields": {"file": argv[1]}})
        return 0
    log.error("usage: python -m app.db migrate | backup FILE")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
