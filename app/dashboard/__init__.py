"""Authenticated private Flask approval dashboard package.

Supports:
- `create_app()` for the Automated Publishing Edition (OAuth + scheduler routes)
- `create_manual_app()` for the standalone Manual Publishing Edition without
  initializing LinkedIn OAuth, token encryption/management, or API publishing.
"""
from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any, Optional

from flask import (
    Blueprint,
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from ..config import BackendConfig, ManualConfig
from ..db import Database
from ..lifecycle import LifecycleError, PostLifecycleService, compute_content_hash
from .queries import BUCKET_DEFINITIONS, MANUAL_BUCKET_DEFINITIONS, DashboardQueries
from .security import (
    LoginThrottle,
    SESSION_COOKIE_NAME,
    ServerSessionManager,
    apply_security_headers,
    require_owner_session,
)

if TYPE_CHECKING:
    from ..oauth import LinkedInOAuthClient
    from ..publisher import LinkedInPostsClient
    from ..scheduler import PublishScheduler
    from ..token_manager import TokenManager

_SPOOFABLE_ACTOR_FIELDS = ("actor", "decided_by", "approved_by", "edited_by", "user")


def _detect_spoofed_actor_fields(db: Database, *, actual_user: str, endpoint: str) -> None:
    """Log if a client attempted to supply an untrusted actor/decided_by override."""
    payload = request.get_json(silent=True)
    found: list[str] = []
    for key in _SPOOFABLE_ACTOR_FIELDS:
        if key in request.form or (isinstance(payload, dict) and key in payload):
            found.append(key)
    if found:
        with db.transaction() as conn:
            db.write_audit(
                conn,
                event_type="security.spoofed_actor_ignored",
                actor=actual_user,
                entity_type="http_request",
                entity_id=endpoint,
                details={"ignored_fields": found},
            )


def _client_ip() -> str:
    return (request.remote_addr or "127.0.0.1").strip()


def _request_value(key: str, default: str = "") -> str:
    if key in request.form:
        return str(request.form.get(key) or "")
    body = request.get_json(silent=True)
    if isinstance(body, dict) and key in body and body[key] is not None:
        return str(body[key])
    return default


def _build_core_dashboard(
    config: BackendConfig | ManualConfig,
    *,
    db: Optional[Database] = None,
    session_manager: Optional[ServerSessionManager] = None,
    login_throttle: Optional[LoginThrottle] = None,
    force_secure_cookies: Optional[bool] = None,
    manual_mode: bool = False,
    tok_mgr: Any = None,
) -> tuple[Flask, Blueprint, dict[str, Any]]:
    """Construct Flask app, shared owner-auth protections, and core draft routes."""
    database = db or Database(config.sqlite_db_path)
    database.initialize()

    lifecycle = PostLifecycleService(database)
    sess_mgr = session_manager or ServerSessionManager(
        config, database, force_secure_cookies=force_secure_cookies
    )
    throttle = login_throttle or LoginThrottle()
    queries = DashboardQueries(database, tz_name=config.app_timezone)
    visible_buckets = (
        MANUAL_BUCKET_DEFINITIONS
        if manual_mode
        else BUCKET_DEFINITIONS
    )

    app = Flask(__name__, template_folder="templates", static_folder="static")
    # Ephemeral runtime secret for flash cookies; primary auth uses ServerSessionManager.
    app.config["SECRET_KEY"] = config.dashboard_secret_key or secrets.token_hex(32)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = sess_mgr.secure_cookies
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024  # 256 KB strict cap for text dashboard requests

    deps: dict[str, Any] = {
        "config": config,
        "db": database,
        "lifecycle": lifecycle,
        "session_manager": sess_mgr,
        "login_throttle": throttle,
        "queries": queries,
        "manual_mode": manual_mode,
    }
    app.extensions["dashboard_deps"] = deps

    owner_required = require_owner_session(sess_mgr, verify_post_csrf=True)
    bp = Blueprint("dashboard", __name__)

    @app.after_request
    def _security_headers(response):
        return apply_security_headers(response)

    @bp.context_processor
    def _inject_shell_context() -> dict[str, Any]:
        sess = getattr(g, "auth_session", None)
        conn_status = (
            tok_mgr.get_connection_status()
            if (sess is not None and not manual_mode and tok_mgr is not None)
            else None
        )
        counts = queries.get_bucket_counts() if sess is not None else None
        return {
            "current_user": sess.username if sess is not None else None,
            "csrf_token": sess.csrf_token if sess is not None else "",
            "app_timezone": config.app_timezone,
            "conn_status": conn_status,
            "nav_counts": counts,
            "manual_mode": manual_mode,
        }

    # ------------------------------------------------------------------
    # Minimal public liveness endpoint (exposes zero secrets/internal info)
    # ------------------------------------------------------------------
    @bp.route("/healthz", methods=["GET"])
    def healthz():
        try:
            with database.read() as conn:
                conn.execute("SELECT 1").fetchone()
            return jsonify({"status": "ok"}), 200
        except Exception:
            return jsonify({"status": "unavailable"}), 503

    # ------------------------------------------------------------------
    # Authentication (owner-only; no public registration)
    # ------------------------------------------------------------------
    @bp.route("/login", methods=["GET", "POST"])
    def login():
        existing = sess_mgr.resolve_session(request.cookies.get(SESSION_COOKIE_NAME))
        if existing is not None and request.method == "GET":
            return redirect(url_for("dashboard.overview"))

        if request.method == "GET":
            return render_template(
                "login.html",
                login_csrf=sess_mgr.issue_login_csrf_token(),
                error_msg="",
            )

        login_csrf = _request_value("login_csrf")
        if not sess_mgr.verify_login_csrf_token(login_csrf):
            with database.transaction() as conn:
                database.write_audit(
                    conn,
                    event_type="security.login_csrf_rejected",
                    actor="anonymous",
                    entity_type="http_request",
                    entity_id="/login",
                    details={"client_ip": _client_ip()},
                )
            abort(403, description="Invalid or expired login security token.")

        username = _request_value("username").strip()
        password = _request_value("password")
        ip = _client_ip()

        allowed, retry_wait = throttle.check_allowed(ip, username)
        if not allowed:
            with database.transaction() as conn:
                database.write_audit(
                    conn,
                    event_type="auth.login_throttled",
                    actor=username or "anonymous",
                    entity_type="auth",
                    entity_id=ip,
                    details={"retry_after_seconds": retry_wait},
                )
            resp = app.make_response(
                render_template(
                    "login.html",
                    login_csrf=sess_mgr.issue_login_csrf_token(),
                    error_msg=f"Too many failed login attempts. Try again in {retry_wait} seconds.",
                )
            )
            resp.status_code = 429
            resp.headers["Retry-After"] = str(retry_wait)
            return resp

        if not sess_mgr.verify_owner_password(username, password):
            locked_now, lock_secs = throttle.record_failure(ip, username)
            with database.transaction() as conn:
                database.write_audit(
                    conn,
                    event_type="auth.login_failed",
                    actor=username or "anonymous",
                    entity_type="auth",
                    entity_id=ip,
                    details={"locked": locked_now},
                )
            resp = app.make_response(
                render_template(
                    "login.html",
                    login_csrf=sess_mgr.issue_login_csrf_token(),
                    error_msg=(
                        f"Too many failed login attempts. Try again in {lock_secs} seconds."
                        if locked_now
                        else "Invalid username or password."
                    ),
                )
            )
            resp.status_code = 429 if locked_now else 401
            if locked_now:
                resp.headers["Retry-After"] = str(lock_secs)
            return resp

        throttle.record_success(ip, username)
        new_sid, _ = sess_mgr.create_session(
            config.dashboard_admin_user,
            previous_sid=request.cookies.get(SESSION_COOKIE_NAME),
            client_ip=ip,
        )
        resp = redirect(url_for("dashboard.overview"))
        sess_mgr.set_session_cookie(resp, new_sid)
        return resp

    @bp.route("/logout", methods=["POST"])
    @owner_required
    def logout():
        sess_mgr.invalidate_session(
            request.cookies.get(SESSION_COOKIE_NAME),
            reason="owner_logout",
            actor=g.authenticated_user,
        )
        resp = redirect(url_for("dashboard.login"))
        sess_mgr.clear_session_cookie(resp)
        return resp

    # ------------------------------------------------------------------
    # Core Shared Draft & Audit Views
    # ------------------------------------------------------------------
    @bp.route("/", methods=["GET"])
    @owner_required
    def overview():
        bucket = (request.args.get("bucket") or "all").strip().lower()
        valid_keys = {b[0] for b in visible_buckets}
        if bucket not in valid_keys:
            bucket = "all"
        drafts = queries.list_drafts(bucket=bucket)
        counts = queries.get_bucket_counts()
        extra: dict[str, Any] = {}
        if manual_mode and "manual_service" in deps:
            msvc = deps["manual_service"]
            extra["manual_upcoming"] = msvc.get_upcoming_scheduled_posts()
            extra["manual_history_recent"] = msvc.get_publishing_history(limit=8)
        return render_template(
            "overview.html",
            bucket=bucket,
            buckets=visible_buckets,
            counts=counts,
            drafts=drafts,
            **extra,
        )

    @bp.route("/drafts/<int:draft_id>", methods=["GET"])
    @owner_required
    def draft_detail(draft_id: int):
        v1 = request.args.get("v1", type=int)
        v2 = request.args.get("v2", type=int)
        detail = queries.get_draft_detail(draft_id, compare_v1=v1, compare_v2=v2)
        if detail is None:
            abort(404)
        extra: dict[str, Any] = {"copy_payload": None, "manual_pub_history": []}
        if manual_mode and "manual_service" in deps:
            msvc = deps["manual_service"]
            try:
                extra["copy_payload"] = msvc.get_approved_copy_payload(draft_id=draft_id)
            except Exception:
                extra["copy_payload"] = None
            extra["manual_pub_history"] = [
                h for h in msvc.get_publishing_history(limit=25) if h["draft_id"] == draft_id
            ]
        return render_template("draft_detail.html", **detail, **extra)

    @bp.route("/history", methods=["GET"])
    @owner_required
    def history():
        data = queries.get_publishing_history_and_audit(limit=100)
        extra: dict[str, Any] = {}
        if manual_mode and "manual_service" in deps:
            extra["manual_history"] = deps["manual_service"].get_publishing_history(limit=100)
        return render_template("history.html", **data, **extra)

    # ------------------------------------------------------------------
    # Core State-Changing Draft Actions (Session-Derived Actor)
    # ------------------------------------------------------------------
    @bp.route("/drafts/<int:draft_id>/edit", methods=["POST"])
    @owner_required
    def edit_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)

        new_text = _request_value("content_text")
        hook_text = request.form.get("hook_text") if "hook_text" in request.form else None
        cta_text = request.form.get("cta_text") if "cta_text" in request.form else None

        try:
            res = lifecycle.edit_draft(
                draft_id=draft_id,
                new_content_text=new_text,
                edited_by=owner,
                hook_text=hook_text,
                cta_text=cta_text,
            )
            flash(
                f"Saved new edited version (hash {res['content_hash'][:12]}...). "
                f"Invalidated {res['invalidated_approvals']} approval(s) and cancelled {res['cancelled_queue_items']} queued job(s).",
                "success",
            )
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/drafts/<int:draft_id>/approve", methods=["POST"])
    @owner_required
    def approve_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)

        note = _request_value("decision_note")
        expected_hash = _request_value("expected_content_hash").strip()

        detail = queries.get_draft_detail(draft_id)
        if detail is None or detail["current_version"] is None:
            abort(404)

        current_ver = detail["current_version"]
        recomputed = compute_content_hash(current_ver["content_text"])
        if recomputed != current_ver["content_hash"]:
            flash("Content SHA-256 verification failed against stored version.", "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

        if expected_hash and expected_hash != recomputed:
            flash("Draft changed since page load (hash mismatch). Refresh and review again.", "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 409

        try:
            lifecycle.approve_draft(draft_id=draft_id, decided_by=owner, note=note)
            flash(f"Draft approved by {owner} (SHA-256 {recomputed[:12]}...).", "success")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/drafts/<int:draft_id>/reject", methods=["POST"])
    @owner_required
    def reject_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        note = _request_value("decision_note")

        try:
            lifecycle.reject_draft(draft_id=draft_id, decided_by=owner, note=note)
            flash("Draft rejected and any active approval/queued jobs cleared.", "success")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    # ------------------------------------------------------------------
    # Safe minimal HTTP error handlers
    # ------------------------------------------------------------------
    @app.errorhandler(403)
    def _forbidden(_err):
        return render_template("error.html", code=403, title="Forbidden", message="Access or security verification denied."), 403

    @app.errorhandler(404)
    def _not_found(_err):
        return render_template("error.html", code=404, title="Not Found", message="The requested resource does not exist."), 404

    return app, bp, deps


def _wants_json_response() -> bool:
    if request.is_json:
        return True
    accept = (request.headers.get("Accept") or "").lower()
    return "application/json" in accept and "text/html" not in accept


def create_manual_app(
    config: ManualConfig,
    *,
    db: Optional[Database] = None,
    session_manager: Optional[ServerSessionManager] = None,
    login_throttle: Optional[LoginThrottle] = None,
    force_secure_cookies: Optional[bool] = None,
) -> Flask:
    """Application factory for the standalone Manual Publishing Edition.

    Strictly omits LinkedIn OAuth, encrypted token management, LinkedIn API
    client initialization, and automated scheduler loops.
    """
    from ..manual_service import (
        ManualConfirmationError,
        ManualPublishingService,
        ManualScheduleError,
    )

    app, bp, deps = _build_core_dashboard(
        config,
        db=db,
        session_manager=session_manager,
        login_throttle=login_throttle,
        force_secure_cookies=force_secure_cookies,
        manual_mode=True,
        tok_mgr=None,
    )
    database: Database = deps["db"]
    lifecycle: PostLifecycleService = deps["lifecycle"]
    queries: DashboardQueries = deps["queries"]
    sess_mgr: ServerSessionManager = deps["session_manager"]
    owner_required = require_owner_session(sess_mgr, verify_post_csrf=True)
    manual_svc = ManualPublishingService(
        database,
        default_timezone=config.app_timezone,
        lifecycle=lifecycle,
    )
    deps["manual_service"] = manual_svc

    def _extract_local_datetime(iso_key: str, date_key: str, time_key: str) -> str:
        direct = _request_value(iso_key).strip()
        if direct:
            return direct
        date_part = _request_value(date_key).strip()
        time_part = _request_value(time_key).strip()
        if not date_part and not time_part:
            return ""
        if not date_part or not time_part:
            return "incomplete-date-or-time"
        normalized_time = f"{time_part}:00" if len(time_part) == 5 else time_part
        return f"{date_part}T{normalized_time}"

    @bp.route("/drafts/new", methods=["GET", "POST"])
    @owner_required
    def manual_new_draft():
        if request.method == "GET":
            return render_template("manual_new_draft.html")

        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)

        title = _request_value("title").strip()
        topic = _request_value("topic").strip()
        target_audience = _request_value("target_audience").strip()
        content_text = _request_value("content_text")
        hook_text = _request_value("hook_text").strip()
        cta_text = _request_value("cta_text").strip()
        workflow_action = _request_value("workflow_action", "raw").strip().lower()

        try:
            created = manual_svc.create_draft(
                title=title,
                topic=topic,
                source_skill="manual-studio",
                target_audience=target_audience,
                content_text=content_text,
                hook_text=hook_text,
                cta_text=cta_text,
                created_by=owner,
            )
            draft_id = int(created["draft_id"])

            if workflow_action == "humanize_audit":
                manual_svc.record_humanized(
                    draft_id=draft_id,
                    content_text=content_text,
                    hook_text=hook_text,
                    cta_text=cta_text,
                    actor=owner,
                )
                audit_res = manual_svc.analyze_draft_quality(content_text)
                manual_svc.record_quality_checked(
                    draft_id=draft_id,
                    content_text=content_text,
                    audit_report=audit_res,
                    submit_for_approval=bool(audit_res["passed"]),
                    actor=owner,
                )
                if audit_res["passed"]:
                    msg = f"Saved Draft #{draft_id} and moved it to PENDING_APPROVAL."
                    if audit_res["warnings"]:
                        msg += " Advisories: " + "; ".join(audit_res["warnings"])
                    flash(msg, "success")
                else:
                    flash(
                        f"Saved Draft #{draft_id} at QUALITY_CHECKED, but blocking issues must be fixed before submission: "
                        + "; ".join(audit_res["warnings"]),
                        "error",
                    )
            else:
                flash(
                    f"Saved Draft #{draft_id} in GENERATED state. Complete humanization and quality checks before approval.",
                    "success",
                )
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return (
                render_template(
                    "manual_new_draft.html",
                    form_data={
                        "title": title,
                        "topic": topic,
                        "target_audience": target_audience,
                        "content_text": content_text,
                        "hook_text": hook_text,
                        "cta_text": cta_text,
                        "workflow_action": workflow_action,
                    },
                ),
                400,
            )

    @bp.route("/drafts/<int:draft_id>/humanize", methods=["POST"])
    @owner_required
    def manual_humanize_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        content_text = _request_value("content_text")
        hook_text = _request_value("hook_text").strip()
        cta_text = _request_value("cta_text").strip()

        try:
            manual_svc.record_humanized(
                draft_id=draft_id,
                content_text=content_text,
                hook_text=hook_text,
                cta_text=cta_text,
                actor=owner,
            )
            flash("Recorded humanized version. Next: run local quality checks.", "success")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/drafts/<int:draft_id>/quality-check", methods=["POST"])
    @owner_required
    def manual_quality_check_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        detail = queries.get_draft_detail(draft_id)
        if detail is None or detail["current_version"] is None:
            abort(404)

        text_to_check = detail["current_version"]["content_text"]
        audit_res = manual_svc.analyze_draft_quality(text_to_check)
        try:
            res = manual_svc.record_quality_checked(
                draft_id=draft_id,
                content_text=text_to_check,
                audit_report=audit_res,
                submit_for_approval=bool(audit_res["passed"]),
                actor=owner,
            )
            if audit_res["passed"]:
                flash(f"Quality check passed ({res['state']}). Ready for owner approval.", "success")
            else:
                flash(
                    "Quality audit recorded issues that block submission: " + "; ".join(audit_res["warnings"]),
                    "error",
                )
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/drafts/<int:draft_id>/submit-approval", methods=["POST"])
    @owner_required
    def manual_submit_for_approval(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        detail = queries.get_draft_detail(draft_id)
        if detail is None or detail["current_version"] is None:
            abort(404)

        audit_res = manual_svc.analyze_draft_quality(detail["current_version"]["content_text"])
        if not audit_res["passed"]:
            flash("Cannot submit for approval until quality issues are resolved: " + "; ".join(audit_res["warnings"]), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400
        try:
            lifecycle.submit_for_approval(draft_id=draft_id, actor=owner)
            flash("Submitted current version for owner approval.", "success")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except LifecycleError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/drafts/<int:draft_id>/approved-copy", methods=["GET"])
    @owner_required
    def manual_approved_copy_json(draft_id: int):
        try:
            payload = manual_svc.get_approved_copy_payload(draft_id=draft_id)
            return jsonify({"ok": True, **payload}), 200
        except (ManualConfirmationError, LifecycleError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @bp.route("/calendar", methods=["GET"])
    @owner_required
    def manual_calendar():
        year = request.args.get("year", type=int)
        month = request.args.get("month", type=int)
        view = (request.args.get("view") or "month").strip().lower()
        focus_date = (request.args.get("date") or "").strip() or None
        cal_data = manual_svc.get_calendar_data(
            year=year,
            month=month,
            view=view,
            focus_date=focus_date,
        )
        return render_template("manual_calendar.html", cal=cal_data)

    @bp.route("/drafts/<int:draft_id>/schedule", methods=["POST"])
    @owner_required
    def manual_schedule_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        scheduled_local = _extract_local_datetime(
            "scheduled_for_local", "scheduled_date", "scheduled_time"
        )
        tz_override = _request_value("scheduled_timezone").strip() or config.app_timezone

        try:
            res = manual_svc.schedule_draft(
                draft_id=draft_id,
                scheduled_for_local=scheduled_local,
                scheduled_timezone=tz_override,
                actor=owner,
            )
            if _wants_json_response():
                return jsonify({"ok": True, **res}), 200
            flash(
                f"Scheduled manual reminder in {res['timezone']} ({res['local_display']}).",
                "success",
            )
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except (ManualScheduleError, LifecycleError) as exc:
            if _wants_json_response():
                return jsonify({"ok": False, "error": str(exc)}), 400
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/queue/<int:queue_id>/reschedule", methods=["POST"])
    @owner_required
    def manual_reschedule_queue(queue_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        scheduled_local = _extract_local_datetime(
            "scheduled_for_local", "scheduled_date", "scheduled_time"
        )
        tz_override = _request_value("scheduled_timezone").strip() or config.app_timezone

        try:
            res = manual_svc.reschedule_scheduled_draft(
                queue_id=queue_id,
                scheduled_for_local=scheduled_local,
                scheduled_timezone=tz_override,
                actor=owner,
            )
            if _wants_json_response():
                return jsonify({"ok": True, **res}), 200
            flash(
                f"Rescheduled manual slot #{queue_id} ({res['local_display']}).",
                "success",
            )
            return redirect(request.referrer or url_for("dashboard.manual_calendar"))
        except (ManualScheduleError, LifecycleError) as exc:
            if _wants_json_response():
                return jsonify({"ok": False, "error": str(exc)}), 400
            flash(str(exc), "error")
            return redirect(request.referrer or url_for("dashboard.manual_calendar")), 400

    @bp.route("/queue/<int:queue_id>/cancel", methods=["POST"])
    @owner_required
    def manual_cancel_queue(queue_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        reason = _request_value("reason", "Cancelled by owner from Manual Studio")

        try:
            res = manual_svc.cancel_scheduled_draft(
                queue_id=queue_id,
                actor=owner,
                reason=reason,
            )
            if _wants_json_response():
                return jsonify({"ok": True, **res}), 200
            flash(f"Cancelled scheduled slot #{queue_id}.", "success")
            return redirect(request.referrer or url_for("dashboard.overview"))
        except LifecycleError as exc:
            if _wants_json_response():
                return jsonify({"ok": False, "error": str(exc)}), 400
            flash(str(exc), "error")
            return redirect(request.referrer or url_for("dashboard.overview")), 400

    @bp.route("/drafts/<int:draft_id>/confirm-published", methods=["POST"])
    @owner_required
    def manual_confirm_published(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)

        confirmed = _request_value("confirm_published").strip().lower() in ("yes", "true", "1")
        if not confirmed:
            msg = "Explicit manual publication confirmation is required."
            if _wants_json_response():
                return jsonify({"ok": False, "error": msg}), 400
            flash(msg, "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

        manual_post_url = _request_value("manual_post_url").strip() or None
        published_at_local = _extract_local_datetime(
            "published_at_local", "published_date", "published_time"
        ) or None
        published_tz = _request_value("published_timezone").strip() or config.app_timezone
        note = _request_value("note").strip()

        try:
            res = manual_svc.confirm_manual_published(
                draft_id=draft_id,
                actor=owner,
                manual_post_url=manual_post_url,
                published_at_local=published_at_local,
                published_timezone=published_tz,
                note=note,
            )
            if _wants_json_response():
                return jsonify({"ok": True, **res}), 200
            flash(f"Recorded manual LinkedIn publication by {owner}.", "success")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except (ManualConfirmationError, ManualScheduleError, LifecycleError) as exc:
            if _wants_json_response():
                return jsonify({"ok": False, "error": str(exc)}), 400
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/drafts/<int:draft_id>/record-missed", methods=["POST"])
    @owner_required
    def manual_record_missed(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        reason = _request_value("reason").strip()
        missed_raw = _request_value("missed", "true").strip().lower()
        missed = missed_raw in ("yes", "true", "1")
        queue_id_raw = _request_value("queue_id").strip()
        queue_id = int(queue_id_raw) if queue_id_raw.isdigit() else None

        try:
            res = manual_svc.record_manual_failure(
                draft_id=draft_id,
                actor=owner,
                reason=reason,
                missed=missed,
                queue_id=queue_id,
            )
            if _wants_json_response():
                return jsonify({"ok": True, **res}), 200
            flash(f"Recorded manual status {res['error_code']}.", "success")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except (ManualConfirmationError, LifecycleError) as exc:
            if _wants_json_response():
                return jsonify({"ok": False, "error": str(exc)}), 400
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    app.register_blueprint(bp)
    return app


def create_app(
    config: BackendConfig,
    *,
    db: Optional[Database] = None,
    oauth_client: Optional[LinkedInOAuthClient] = None,
    token_manager: Optional[TokenManager] = None,
    posts_client: Optional[LinkedInPostsClient] = None,
    scheduler: Optional[PublishScheduler] = None,
    session_manager: Optional[ServerSessionManager] = None,
    login_throttle: Optional[LoginThrottle] = None,
    force_secure_cookies: Optional[bool] = None,
) -> Flask:
    """Application factory for the Automated Publishing Edition Flask console."""
    from ..oauth import LinkedInOAuthClient, OAuthError
    from ..publisher import LinkedInPostsClient
    from ..scheduler import PublishScheduler, ScheduleValidationError, SchedulerError, resolve_schedule_utc
    from ..token_manager import TokenManager

    database = db or Database(config.sqlite_db_path)
    database.initialize()
    oauth = oauth_client or LinkedInOAuthClient(config, database)
    tok_mgr = token_manager or TokenManager(config, database, oauth_client=oauth)
    client = posts_client or LinkedInPostsClient(config)
    lifecycle = PostLifecycleService(database)
    sched = scheduler or PublishScheduler(
        config=config,
        db=database,
        token_manager=tok_mgr,
        posts_client=client,
        lifecycle=lifecycle,
    )

    app, bp, deps = _build_core_dashboard(
        config,
        db=database,
        session_manager=session_manager,
        login_throttle=login_throttle,
        force_secure_cookies=force_secure_cookies,
        manual_mode=False,
        tok_mgr=tok_mgr,
    )
    deps.update(
        {
            "oauth_client": oauth,
            "token_manager": tok_mgr,
            "posts_client": client,
            "scheduler": sched,
        }
    )
    sess_mgr: ServerSessionManager = deps["session_manager"]
    owner_required = require_owner_session(sess_mgr, verify_post_csrf=True)
    queries: DashboardQueries = deps["queries"]

    @bp.route("/ambiguous", methods=["GET"])
    @owner_required
    def ambiguous_queue():
        items = queries.list_ambiguous_outcomes()
        return render_template("ambiguous.html", items=items)

    @bp.route("/connection", methods=["GET"])
    @owner_required
    def connection():
        status = tok_mgr.get_connection_status()
        return render_template("connection.html", status=status)

    @bp.route("/drafts/<int:draft_id>/schedule", methods=["POST"])
    @owner_required
    def schedule_draft(draft_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        scheduled_local = _request_value("scheduled_for_local").strip()

        try:
            resolve_schedule_utc(scheduled_local, config.app_timezone)
            res = lifecycle.queue_approved_post(
                draft_id=draft_id,
                scheduled_for_local=scheduled_local,
                scheduled_timezone=config.app_timezone,
                actor=owner,
            )
            flash(
                f"Queued for publication in {config.app_timezone} (UTC {res['scheduled_for_utc']}).",
                "success",
            )
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id))
        except (ScheduleValidationError, LifecycleError) as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.draft_detail", draft_id=draft_id)), 400

    @bp.route("/queue/<int:queue_id>/reschedule", methods=["POST"])
    @owner_required
    def reschedule_queue(queue_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        scheduled_local = _request_value("scheduled_for_local").strip()

        try:
            res = sched.reschedule_job(
                queue_id=queue_id,
                scheduled_for_local=scheduled_local,
                scheduled_timezone=config.app_timezone,
                actor=owner,
            )
            flash(f"Rescheduled queue #{queue_id} (UTC {res['scheduled_for_utc']}).", "success")
            return redirect(request.referrer or url_for("dashboard.overview", bucket="scheduled"))
        except (ScheduleValidationError, SchedulerError) as exc:
            flash(str(exc), "error")
            return redirect(request.referrer or url_for("dashboard.overview", bucket="scheduled")), 400

    @bp.route("/queue/<int:queue_id>/cancel", methods=["POST"])
    @owner_required
    def cancel_queue(queue_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        reason = _request_value("reason", "Cancelled by owner from dashboard")

        try:
            sched.cancel_job(queue_id=queue_id, actor=owner, reason=reason)
            flash(f"Cancelled queued post #{queue_id}.", "success")
            return redirect(request.referrer or url_for("dashboard.overview"))
        except (SchedulerError, LifecycleError) as exc:
            flash(str(exc), "error")
            return redirect(request.referrer or url_for("dashboard.overview")), 400

    @bp.route("/queue/<int:queue_id>/reconcile", methods=["POST"])
    @owner_required
    def reconcile_queue(queue_id: int):
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)

        confirmed = _request_value("confirm_reconcile").strip().lower() == "yes"
        outcome = _request_value("outcome").strip().upper()
        urn = _request_value("linkedin_post_urn").strip()
        note = _request_value("note").strip()

        if not confirmed:
            flash("Explicit reconciliation confirmation is required.", "error")
            return redirect(url_for("dashboard.ambiguous_queue")), 400

        try:
            res = sched.reconcile_ambiguous_job(
                queue_id=queue_id,
                outcome=outcome,
                actor=owner,
                linkedin_post_urn=urn or None,
                note=note,
            )
            flash(f"Queue #{queue_id} reconciled as {res['status']} by {owner}.", "success")
            return redirect(url_for("dashboard.ambiguous_queue"))
        except SchedulerError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.ambiguous_queue")), 400

    @bp.route("/linkedin/connect", methods=["POST"])
    @owner_required
    def linkedin_connect():
        try:
            auth_url, _ = oauth.build_authorization_url()
            return redirect(auth_url)
        except Exception as exc:
            flash(f"Could not initiate LinkedIn OAuth: {exc}", "error")
            return redirect(url_for("dashboard.connection")), 400

    @bp.route("/auth/linkedin/callback", methods=["GET"])
    @owner_required
    def linkedin_callback():
        owner = g.authenticated_user
        try:
            status = tok_mgr.connect_from_callback(request.args, actor=owner)
            if status.get("permissions_verified"):
                flash("Personal LinkedIn account connected and publishing permission verified.", "success")
            else:
                flash(
                    "LinkedIn profile connected, but w_member_social permission was NOT granted. Publishing remains blocked.",
                    "error",
                )
            return redirect(url_for("dashboard.connection"))
        except OAuthError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard.connection")), 400

    @bp.route("/linkedin/disconnect", methods=["POST"])
    @owner_required
    def linkedin_disconnect():
        owner = g.authenticated_user
        _detect_spoofed_actor_fields(database, actual_user=owner, endpoint=request.path)
        tok_mgr.disconnect(actor=owner)
        flash("Disconnected personal LinkedIn account and wiped local encrypted credentials.", "success")
        return redirect(url_for("dashboard.connection"))

    app.register_blueprint(bp)
    return app
