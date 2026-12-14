"""WSGI entrypoint for the private single-process Flask approval dashboard (Stage 6).

Validates configuration and encryption key material before creating the Flask
application. Never starts any background scheduler loops inside the web server.

Recommended production/staging usage (single process, threaded):
  gunicorn -w 1 --threads 4 -b 127.0.0.1:8080 app.wsgi:application
or:
  waitress-serve --host=127.0.0.1 --port=8080 --threads=4 --call app.wsgi:create_wsgi_app
"""
from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Optional

from flask import Flask

from .config import ConfigError, DEFAULT_ENV_FILE
from .crypto import CryptoError
from .dashboard import create_app
from .scheduler_cli import validate_runtime_environment

LOGGER = logging.getLogger("linkedin_agent.wsgi")


def create_wsgi_app(
    *,
    env_file: Optional[Path] = DEFAULT_ENV_FILE,
    environ: Optional[dict[str, str]] = None,
    force_secure_cookies: Optional[bool] = None,
) -> Flask:
    """Validate backend configuration & construct the single-process Flask WSGI app."""
    config = validate_runtime_environment(env_file=env_file, environ=environ)
    app = create_app(config, force_secure_cookies=force_secure_cookies)
    LOGGER.info(
        "Initialized single-process Flask approval dashboard (%s).",
        config.redacted_summary(),
    )
    return app


def __getattr__(name: str) -> Flask:
    """Allow `gunicorn -w 1 app.wsgi:application` without failing test imports."""
    if name == "application":
        return create_wsgi_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        app = create_wsgi_app()
    except (ConfigError, CryptoError) as exc:
        LOGGER.error("Dashboard configuration validation failed: %s", exc)
        return 2
    LOGGER.warning(
        "Starting Flask built-in server bound to 127.0.0.1:8080 for local development only "
        "(place behind a trusted HTTPS tunnel or reverse proxy; use a WSGI server in production)."
    )
    app.run(host="127.0.0.1", port=8080, debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
