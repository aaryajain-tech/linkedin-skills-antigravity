"""Standalone WSGI entrypoint for the Manual Publishing Edition (Stage 1).

Requires only dashboard authentication, timezone (`Asia/Kolkata` default), and
`data/manual_studio.db`. Does NOT initialize LinkedIn OAuth, encrypted token
management, LinkedIn API publishing, or automated scheduler threads.

Recommended usage (single process, threaded):
  gunicorn -w 1 --threads 4 -b 127.0.0.1:8080 app.manual_wsgi:application
or local dev:
  python -m app.manual_wsgi
"""
from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Optional

from flask import Flask

from .config import ConfigError, DEFAULT_MANUAL_ENV_FILE, load_manual_config
from .dashboard import create_manual_app

LOGGER = logging.getLogger("linkedin_agent.manual_wsgi")


def create_manual_wsgi_app(
    *,
    env_file: Optional[Path] = DEFAULT_MANUAL_ENV_FILE,
    environ: Optional[dict[str, str]] = None,
    force_secure_cookies: Optional[bool] = None,
) -> Flask:
    """Validate manual configuration and return the isolated Manual Studio Flask app."""
    config = load_manual_config(env_file=env_file, environ=environ, require_secrets=True)
    app = create_manual_app(config, force_secure_cookies=force_secure_cookies)
    LOGGER.info(
        "Initialized standalone Manual Studio dashboard (%s).",
        config.redacted_summary(),
    )
    return app


def __getattr__(name: str) -> Flask:
    """Allow `gunicorn -w 1 app.manual_wsgi:application` cleanly without import side effects."""
    if name == "application":
        return create_manual_wsgi_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        app = create_manual_wsgi_app()
    except ConfigError as exc:
        LOGGER.error("Manual Studio configuration validation failed: %s", exc)
        return 2
    LOGGER.info("Starting Manual Studio dashboard on http://127.0.0.1:8080 (manual publish mode).")
    app.run(host="127.0.0.1", port=8080, debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
