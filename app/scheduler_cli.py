"""Operational CLI entrypoint for the publishing scheduler worker (Stage 6).

Strictly separated from the Flask web dashboard process so multi-worker HTTP
serving can never spawn competing scheduler loops. Validates configuration and
encryption keys before initialization and supports graceful shutdown on
SIGINT/SIGTERM.
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
import signal
import sys
import threading
from typing import Any, Optional, Sequence

from .config import BackendConfig, ConfigError, DEFAULT_ENV_FILE, load_config
from .crypto import CryptoError, TokenCipher
from .db import Database
from .publisher import LinkedInPostsClient
from .scheduler import PublishScheduler
from .token_manager import TokenManager

LOGGER = logging.getLogger("linkedin_agent.scheduler_cli")


def validate_runtime_environment(
    *,
    env_file: Optional[Path] = DEFAULT_ENV_FILE,
    environ: Optional[dict[str, str]] = None,
) -> BackendConfig:
    """Validate configuration variables and encryption key prior to startup."""
    config = load_config(env_file=env_file, environ=environ, require_secrets=True)
    # Fail fast if TOKEN_ENCRYPTION_KEY is malformed or not 256-bit base64.
    TokenCipher(config.token_encryption_key)
    return config


def build_scheduler_dependencies(config: BackendConfig) -> tuple[Database, PublishScheduler]:
    """Initialize SQLite DB, token manager, Posts client, and scheduler worker."""
    db = Database(config.sqlite_db_path)
    db.initialize()
    token_manager = TokenManager(config, db)
    posts_client = LinkedInPostsClient(config)
    scheduler = PublishScheduler(
        config=config,
        db=db,
        token_manager=token_manager,
        posts_client=posts_client,
    )
    return db, scheduler


def run_scheduler_tick(
    scheduler: PublishScheduler,
    *,
    worker_id: str = "scheduler_worker",
    max_jobs: int = 10,
) -> dict[str, Any]:
    """Execute one crash-recovery + due-job pass and log sanitized summary."""
    summary = scheduler.run_pending(worker_id=worker_id, max_jobs=max_jobs, recover_stale=True)
    recovered = len(summary["recovered_stale_locks"])
    processed = summary["processed"]
    if recovered or processed:
        statuses = {
            "recovered_stale": recovered,
            "processed_count": len(processed),
            "outcomes": [
                {"queue_id": item.get("queue_id"), "status": item.get("status")}
                for item in processed
            ],
        }
        LOGGER.info("Scheduler tick completed: %s", statuses)
    return summary


def run_scheduler_loop(
    scheduler: PublishScheduler,
    *,
    poll_seconds: int = 30,
    max_jobs: int = 10,
    worker_id: str = "scheduler_worker",
    stop_event: Optional[threading.Event] = None,
    max_ticks: Optional[int] = None,
) -> int:
    """Poll periodically until `stop_event` is set or `max_ticks` completes."""
    stopper = stop_event or threading.Event()
    interval = max(1, int(poll_seconds))
    ticks = 0
    LOGGER.info(
        "Scheduler loop started (worker_id=%s, poll_seconds=%s, timezone=%s).",
        worker_id,
        interval,
        scheduler.config.app_timezone,
    )
    while not stopper.is_set():
        try:
            run_scheduler_tick(scheduler, worker_id=worker_id, max_jobs=max_jobs)
        except Exception:
            LOGGER.exception("Unexpected error during scheduler tick; waiting for next interval.")
        ticks += 1
        if max_ticks is not None and ticks >= max_ticks:
            break
        stopper.wait(timeout=interval)
    LOGGER.info("Scheduler loop stopped cleanly after %d tick(s).", ticks)
    return ticks


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the Phase 2 backend LinkedIn publishing scheduler."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-config", action="store_true", help="Validate config/DB and exit without publishing.")
    mode.add_argument("--once", action="store_true", help="Run a single scheduler tick and exit cleanly.")
    mode.add_argument("--loop", action="store_true", help="Run periodic polling until SIGINT/SIGTERM.")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE), help="Path to .env.backend file.")
    parser.add_argument("--poll-seconds", type=int, default=30, help="Polling interval in seconds for --loop (min 5).")
    parser.add_argument("--max-jobs", type=int, default=10, help="Max due jobs per tick.")
    parser.add_argument("--worker-id", default="scheduler_worker", help="Worker identifier recorded in audit log.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None, *, environ: Optional[dict[str, str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = parse_args(argv)
    env_path = Path(args.env_file) if args.env_file else None

    try:
        config = validate_runtime_environment(env_file=env_path, environ=environ)
    except (ConfigError, CryptoError) as exc:
        LOGGER.error("Startup configuration validation failed: %s", exc)
        return 2

    db, scheduler = build_scheduler_dependencies(config)
    LOGGER.info("Validated backend config: %s", config.redacted_summary())

    if args.check_config:
        with db.read() as conn:
            conn.execute("SELECT 1").fetchone()
        LOGGER.info("Configuration and SQLite check succeeded cleanly.")
        return 0

    if args.once:
        run_scheduler_tick(scheduler, worker_id=args.worker_id, max_jobs=args.max_jobs)
        return 0

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        LOGGER.info("Received signal %s; initiating graceful scheduler shutdown.", signum)
        stop_event.set()

    is_main_thread = threading.current_thread() is threading.main_thread()
    prev_int = signal.getsignal(signal.SIGINT) if is_main_thread else None
    prev_term = signal.getsignal(signal.SIGTERM) if (is_main_thread and hasattr(signal, "SIGTERM")) else None
    if is_main_thread:
        signal.signal(signal.SIGINT, _handle_signal)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handle_signal)
    try:
        run_scheduler_loop(
            scheduler,
            poll_seconds=max(5, int(args.poll_seconds)),
            max_jobs=args.max_jobs,
            worker_id=args.worker_id,
            stop_event=stop_event,
        )
    finally:
        if is_main_thread and prev_int is not None:
            signal.signal(signal.SIGINT, prev_int)
        if is_main_thread and prev_term is not None and hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, prev_term)
    return 0


if __name__ == "__main__":
    sys.exit(main())
