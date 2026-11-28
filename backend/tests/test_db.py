"""The database of the app: migrations, readiness and backup."""

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app

NOTES = "CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL);"
COLOR = "ALTER TABLE notes ADD COLUMN color TEXT NOT NULL DEFAULT 'yellow';"


@pytest.fixture
def migrations(tmp_path: Path) -> Path:
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001_notes.sql").write_text(NOTES)
    return folder


def tables(path: str) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def test_migrations_run_once_and_in_name_order(tmp_path: Path, migrations: Path) -> None:
    path = str(tmp_path / "data" / "app.db")
    (migrations / "0002_color.sql").write_text(COLOR)
    assert db.migrate(path, migrations) == ["0001_notes.sql", "0002_color.sql"]
    assert db.migrate(path, migrations) == []
    assert db.pending(path, migrations) == []
    conn = db.connect(path)
    conn.execute("INSERT INTO notes (text) VALUES (?)", ("hello",))
    assert conn.execute("SELECT color FROM notes").fetchone()["color"] == "yellow"
    conn.close()


def test_a_new_migration_is_applied_on_top_of_the_existing_data(
    tmp_path: Path, migrations: Path
) -> None:
    path = str(tmp_path / "app.db")
    db.migrate(path, migrations)
    (migrations / "0002_color.sql").write_text(COLOR)
    assert [f.name for f in db.pending(path, migrations)] == ["0002_color.sql"]
    assert db.migrate(path, migrations) == ["0002_color.sql"]


def test_a_failing_migration_leaves_nothing_behind(tmp_path: Path, migrations: Path) -> None:
    path = str(tmp_path / "app.db")
    (migrations / "0002_broken.sql").write_text("CREATE TABLE tags (id INTEGER); NOT SQL;")
    with pytest.raises(sqlite3.Error):
        db.migrate(path, migrations)
    assert "notes" in tables(path) and "tags" not in tables(path)
    assert [f.name for f in db.pending(path, migrations)] == ["0002_broken.sql"]


def test_a_migration_with_a_wrong_name_is_refused(tmp_path: Path, migrations: Path) -> None:
    (migrations / "add-tags.sql").write_text("CREATE TABLE tags (id INTEGER);")
    with pytest.raises(ValueError, match="NNNN_name.sql"):
        db.migrate(str(tmp_path / "app.db"), migrations)


def test_the_template_ships_without_migrations() -> None:
    assert sorted(p.name for p in db.MIGRATIONS.glob("*.sql")) == []


def test_ready_without_a_database_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(db.DB_ENV, raising=False)
    assert db.database_path() == ""
    assert db.problem("") == ""
    assert TestClient(create_app()).get("/api/ready").json() == {"status": "ready"}


def test_the_app_migrates_at_start_and_is_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, migrations: Path
) -> None:
    path = str(tmp_path / "app.db")
    monkeypatch.setenv(db.DB_ENV, path)
    monkeypatch.setattr(db, "MIGRATIONS", migrations)
    client = TestClient(create_app())
    assert "notes" in tables(path)
    assert client.get("/api/ready").json() == {"status": "ready"}


def test_ready_says_why_the_database_cannot_serve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, migrations: Path
) -> None:
    path = str(tmp_path / "app.db")
    monkeypatch.setenv(db.DB_ENV, path)
    client = TestClient(create_app())
    monkeypatch.setattr(db, "MIGRATIONS", migrations)
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not ready", "reason": "migrations pending"}
    assert client.get("/api/health").status_code == 200

    monkeypatch.setenv(db.DB_ENV, str(tmp_path / "missing" / "folder" / "app.db"))
    response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json()["reason"] == "database unreachable"


def test_backup_is_a_database_with_the_same_data(tmp_path: Path, migrations: Path) -> None:
    path = str(tmp_path / "app.db")
    copy = str(tmp_path / "copy.db")
    db.migrate(path, migrations)
    conn = db.connect(path)
    conn.execute("INSERT INTO notes (text) VALUES (?)", ("keep me",))
    conn.commit()
    db.backup(path, copy)
    conn.close()
    restored = db.connect(copy)
    assert restored.execute("SELECT text FROM notes").fetchone()["text"] == "keep me"
    assert db.pending(copy, migrations) == []
    restored.close()


def test_the_command_line_migrates_and_backs_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "app.db"
    monkeypatch.setenv(db.DB_ENV, str(path))
    assert db.main(["migrate"]) == 0
    assert db.main(["backup", str(tmp_path / "copy.db")]) == 0
    assert (tmp_path / "copy.db").exists()
    assert db.main(["restore"]) == 1
    monkeypatch.delenv(db.DB_ENV)
    assert db.main(["migrate"]) == 1
