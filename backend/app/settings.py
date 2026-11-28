"""Configuration of the app: every environment variable it reads is declared here, once.

The rest of the app asks `settings.get("NAME")` and never reads the environment itself, so this
file is the whole list of what an environment must provide. APP_ENV names the environment
(development, staging, production). A setting can be required in some of them: when one is
missing the app does not start, and says which names are missing (never a value).

    python -m app.settings        what the app reads and whether this environment provides it
"""

import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from app import observability

ENV_VAR = "APP_ENV"
ENVIRONMENTS = ("development", "staging", "production")
DEPLOYED = ("staging", "production")
log = logging.getLogger("app.settings")


class ConfigError(RuntimeError):
    """The environment does not provide what the app needs to start."""


@dataclass(frozen=True)
class Setting:
    """One environment variable. `required_in` lists the environments where it must be set;
    `secret` keeps its value out of every output."""

    name: str
    help: str
    default: str = ""
    required_in: tuple[str, ...] = ()
    secret: bool = False


# A new variable is a new line here. Example of one that staging and production must provide:
#   Setting("PAYMENTS_API_KEY", "key of the payment service", required_in=DEPLOYED, secret=True)
SETTINGS: tuple[Setting, ...] = (
    Setting(ENV_VAR, "environment: " + ", ".join(ENVIRONMENTS), default="development"),
    Setting("APP_VERSION", "version running, set when the image is built", default="dev"),
    Setting("APP_COMMIT", "commit running, set when the image is built", default="unknown"),
    Setting("APP_DB_PATH", "file of the SQLite database; empty = the app has no database"),
    Setting("STATIC_DIR", "folder of the built frontend, served at /"),
    Setting("LOG_LEVEL", "level of the app's logs", default="INFO"),
)


def _source(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _declared(name: str, settings: tuple[Setting, ...] | None) -> Setting:
    for setting in SETTINGS if settings is None else settings:
        if setting.name == name:
            return setting
    raise KeyError(f"{name} is not declared in app/settings.py")


def get(
    name: str,
    environ: Mapping[str, str] | None = None,
    settings: tuple[Setting, ...] | None = None,
) -> str:
    """Value of a declared setting: the environment's, or its default when unset or empty."""
    setting = _declared(name, settings)
    return _source(environ).get(name, "") or setting.default


def environment(environ: Mapping[str, str] | None = None) -> str:
    """Name of the environment the app runs in."""
    return get(ENV_VAR, environ)


def problems(
    environ: Mapping[str, str] | None = None, settings: tuple[Setting, ...] | None = None
) -> list[str]:
    """Why the app cannot start with this environment ([] = it can)."""
    env = environment(environ)
    if env not in ENVIRONMENTS:
        return [f"{ENV_VAR} must be one of {', '.join(ENVIRONMENTS)} (it is {env!r})"]
    return [
        f"{setting.name} is required in {env}: {setting.help}"
        for setting in (SETTINGS if settings is None else settings)
        if env in setting.required_in and not _source(environ).get(setting.name)
    ]


def check(
    environ: Mapping[str, str] | None = None, settings: tuple[Setting, ...] | None = None
) -> None:
    """Stop the start when the environment is incomplete."""
    if found := problems(environ, settings):
        raise ConfigError("; ".join(found))


def describe(
    environ: Mapping[str, str] | None = None, settings: tuple[Setting, ...] | None = None
) -> list[dict[str, str]]:
    """One row per setting: where its value comes from, and the value unless it is secret."""
    env = environment(environ)
    rows = []
    for setting in SETTINGS if settings is None else settings:
        given = bool(_source(environ).get(setting.name))
        missing = not given and env in setting.required_in
        value = get(setting.name, environ, settings)
        rows.append(
            {
                "name": setting.name,
                "state": "set" if given else "missing" if missing else "default",
                "value": "***" if setting.secret and value else value,
                "help": setting.help,
            }
        )
    return rows


def main() -> int:
    observability.configure_logging()
    for row in describe():
        log.info("setting", extra={"fields": row})
    found = problems()
    for problem in found:
        log.error(problem)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
