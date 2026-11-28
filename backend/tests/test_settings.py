"""Configuration per environment: one list of settings, and no start when one is missing."""

import logging
import re
from pathlib import Path

import pytest

from app import settings
from app.main import create_app
from app.settings import DEPLOYED, ConfigError, Setting

APP = Path(settings.__file__).resolve().parent
KEY = Setting("PAYMENTS_API_KEY", "key of the payment service", required_in=DEPLOYED, secret=True)
WITH_KEY = (*settings.SETTINGS, KEY)


def test_default_environment_is_development() -> None:
    assert settings.environment({}) == "development"
    assert settings.problems({}) == []


def test_value_comes_from_the_environment_or_the_default() -> None:
    assert settings.get("LOG_LEVEL", {}) == "INFO"
    assert settings.get("LOG_LEVEL", {"LOG_LEVEL": "DEBUG"}) == "DEBUG"
    assert settings.get("LOG_LEVEL", {"LOG_LEVEL": ""}) == "INFO"


def test_undeclared_setting_cannot_be_read() -> None:
    with pytest.raises(KeyError, match="NOT_DECLARED is not declared"):
        settings.get("NOT_DECLARED", {})


def test_unknown_environment_is_a_problem() -> None:
    found = settings.problems({"APP_ENV": "prod"})
    assert len(found) == 1
    assert "APP_ENV must be one of development, staging, production" in found[0]


def test_required_setting_is_not_needed_in_development() -> None:
    assert settings.problems({}, WITH_KEY) == []


@pytest.mark.parametrize("env", DEPLOYED)
def test_required_setting_missing_is_a_problem_where_it_is_required(env: str) -> None:
    assert settings.problems({"APP_ENV": env}, WITH_KEY) == [
        f"PAYMENTS_API_KEY is required in {env}: key of the payment service"
    ]
    assert settings.problems({"APP_ENV": env, "PAYMENTS_API_KEY": ""}, WITH_KEY) != []


def test_required_setting_present_is_no_problem() -> None:
    environ = {"APP_ENV": "production", "PAYMENTS_API_KEY": "test-token"}
    assert settings.problems(environ, WITH_KEY) == []
    settings.check(environ, WITH_KEY)


def test_check_names_every_missing_setting_and_no_value() -> None:
    other = Setting("MAIL_HOST", "mail server", required_in=("production",))
    with pytest.raises(ConfigError) as err:
        settings.check({"APP_ENV": "production"}, (*WITH_KEY, other))
    assert "PAYMENTS_API_KEY is required in production" in str(err.value)
    assert "MAIL_HOST is required in production" in str(err.value)


def test_describe_never_shows_a_secret_value() -> None:
    environ = {"APP_ENV": "staging", "PAYMENTS_API_KEY": "test-token", "LOG_LEVEL": "DEBUG"}
    rows = {row["name"]: row for row in settings.describe(environ, WITH_KEY)}
    assert rows["PAYMENTS_API_KEY"]["state"] == "set"
    assert rows["PAYMENTS_API_KEY"]["value"] == "***"
    assert rows["LOG_LEVEL"] == {
        "name": "LOG_LEVEL",
        "state": "set",
        "value": "DEBUG",
        "help": "level of the app's logs",
    }
    assert rows["APP_COMMIT"]["state"] == "default"
    assert rows["APP_COMMIT"]["value"] == "unknown"


def test_describe_marks_what_is_missing() -> None:
    rows = {row["name"]: row for row in settings.describe({"APP_ENV": "staging"}, WITH_KEY)}
    assert rows["PAYMENTS_API_KEY"]["state"] == "missing"
    assert rows["PAYMENTS_API_KEY"]["value"] == ""


def test_app_does_not_start_when_the_environment_is_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "SETTINGS", WITH_KEY)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("PAYMENTS_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="PAYMENTS_API_KEY is required in production"):
        create_app()
    monkeypatch.setenv("PAYMENTS_API_KEY", "test-token")
    assert create_app().title == "app"


def test_command_reports_the_settings_and_fails_on_a_problem(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings.observability, "configure_logging", lambda: None)
    monkeypatch.setattr(settings.log, "propagate", True)
    monkeypatch.delenv("APP_ENV", raising=False)
    with caplog.at_level(logging.INFO, logger="app.settings"):
        assert settings.main() == 0
        monkeypatch.setenv("APP_ENV", "nowhere")
        assert settings.main() == 1
    assert any("APP_ENV must be one of" in record.getMessage() for record in caplog.records)


def test_the_app_reads_the_environment_only_through_settings() -> None:
    direct = re.compile(r"os\.environ|os\.getenv|\bgetenv\(")
    offenders = [
        file.name
        for file in sorted(APP.glob("**/*.py"))
        if file.name != "settings.py" and direct.search(file.read_text(encoding="utf-8"))
    ]
    assert offenders == []
