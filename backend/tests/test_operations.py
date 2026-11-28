"""Readiness, version, static frontend and request logs: what operations rely on."""

import asyncio
import json
import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from app.main import app, create_app
from app.observability import (
    REQUEST_LOGGER,
    JsonFormatter,
    RequestLogMiddleware,
    configure_logging,
)

client = TestClient(app)


class Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def records() -> Iterator[Records]:
    handler = Records()
    previous = REQUEST_LOGGER.level
    REQUEST_LOGGER.addHandler(handler)
    REQUEST_LOGGER.setLevel(logging.DEBUG)
    yield handler
    REQUEST_LOGGER.removeHandler(handler)
    REQUEST_LOGGER.setLevel(previous)


def fields(record: logging.LogRecord) -> dict[str, object]:
    return dict(record.__dict__["fields"])


def test_ready_answers() -> None:
    response = client.get("/api/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_version_is_dev_outside_an_image() -> None:
    assert client.get("/api/version").json() == {
        "version": "dev",
        "commit": "unknown",
        "environment": "development",
    }


def test_version_reports_what_the_image_was_built_from(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_VERSION", "1.2.0")
    monkeypatch.setenv("APP_COMMIT", "abc123")
    monkeypatch.setenv("APP_ENV", "staging")
    assert client.get("/api/version").json() == {
        "version": "1.2.0",
        "commit": "abc123",
        "environment": "staging",
    }


def test_built_frontend_is_served_next_to_the_api(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<html>app</html>")
    with_frontend = TestClient(create_app(str(tmp_path)))
    assert with_frontend.get("/").text == "<html>app</html>"
    assert with_frontend.get("/api/health").json() == {"status": "ok"}


def test_missing_frontend_folder_leaves_the_api_working(tmp_path: Path) -> None:
    api_only = TestClient(create_app(str(tmp_path / "missing")))
    assert api_only.get("/").status_code == 404
    assert api_only.get("/api/health").status_code == 200


def test_every_request_is_logged_without_its_query_string(records: Records) -> None:
    response = client.get("/api/version?email=someone@example.com")
    logged = fields(records.records[-1])
    assert logged["method"] == "GET"
    assert logged["path"] == "/api/version"
    assert logged["status"] == 200
    assert logged["request_id"] == response.headers["x-request-id"]
    assert isinstance(logged["duration_ms"], float)
    assert records.records[-1].levelno == logging.INFO


def test_health_probes_are_logged_only_at_debug(records: Records) -> None:
    client.get("/api/health")
    assert records.records[-1].levelno == logging.DEBUG


def test_a_safe_incoming_request_id_is_kept(records: Records) -> None:
    response = client.get("/api/ready", headers={"X-Request-ID": "proxy-42"})
    assert response.headers["x-request-id"] == "proxy-42"
    assert fields(records.records[-1])["request_id"] == "proxy-42"


def test_an_unsafe_incoming_request_id_is_replaced() -> None:
    response = client.get("/api/ready", headers={"X-Request-ID": 'x" injected="1'})
    assert response.headers["x-request-id"] != 'x" injected="1'
    assert len(response.headers["x-request-id"]) == 32


def test_a_failing_request_is_logged_as_500(records: Records) -> None:
    broken = create_app()

    @broken.get("/api/boom")
    def boom() -> None:
        raise RuntimeError("boom")

    response = TestClient(broken, raise_server_exceptions=False).get("/api/boom")
    assert response.status_code == 500
    assert fields(records.records[-1])["status"] == 500


def test_events_that_are_not_http_pass_through(records: Records) -> None:
    with TestClient(create_app()):
        pass  # startup and shutdown are "lifespan" events, not requests
    assert records.records == []


def test_log_lines_are_json_with_the_extra_fields() -> None:
    record = logging.LogRecord("app.x", logging.INFO, __file__, 1, "saved %s", ("note",), None)
    record.fields = {"note_id": 7}
    entry = json.loads(JsonFormatter().format(record))
    assert entry["message"] == "saved note"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "app.x"
    assert entry["note_id"] == 7
    assert entry["time"].endswith("+00:00")


def test_log_lines_carry_the_exception() -> None:
    try:
        raise ValueError("bad value")
    except ValueError:
        record = logging.LogRecord(
            "app.x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info()
        )
    assert "ValueError: bad value" in json.loads(JsonFormatter().format(record))["exception"]


def test_log_level_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "warning")
    configure_logging()
    assert logging.getLogger("app").level == logging.WARNING
    monkeypatch.delenv("LOG_LEVEL")
    configure_logging()
    assert logging.getLogger("app").level == logging.INFO


def test_the_middleware_ignores_other_protocols() -> None:
    seen: list[str] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope["type"])

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        seen.append(message["type"])

    asyncio.run(RequestLogMiddleware(inner)({"type": "websocket"}, receive, send))
    assert seen == ["websocket"]
