"""Read-only dashboard query and version-diff helpers (Stage 5).

Formats UTC timestamps for display in `Asia/Kolkata` while retaining raw UTC
values, summarizes counts across lifecycle buckets, and redacts any unexpected
secrets defensively.
"""
from __future__ import annotations

from datetime import datetime, timezone
import difflib
import json
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..db import Database, sanitize_details

BUCKET_DEFINITIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("all", "All Drafts", ()),
    ("generated", "Generated", ("GENERATED",)),
    ("ready_review", "Humanized & Audited", ("HUMANIZED", "QUALITY_CHECKED")),
    ("pending", "Pending Approval", ("PENDING_APPROVAL", "EDITED")),
    ("approved", "Approved", ("APPROVED",)),
    ("scheduled", "Scheduled / In-Flight", ("QUEUED", "PUBLISHING")),
    ("published", "Published", ("PUBLISHED",)),
    ("failed", "Failed", ("FAILED",)),
    ("ambiguous", "Ambiguous Outcomes", ("AMBIGUOUS_TIMEOUT",)),
    ("archived", "Rejected / Cancelled", ("REJECTED", "CANCELLED")),
)

MANUAL_BUCKET_DEFINITIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("all", "Total Drafts", ()),
    ("pending", "Awaiting Approval", ("PENDING_APPROVAL", "EDITED")),
    ("generated", "Raw Drafts", ("GENERATED",)),
    ("ready_review", "Humanized / Audited", ("HUMANIZED", "QUALITY_CHECKED")),
    ("approved", "Approved", ("APPROVED",)),
    ("scheduled", "Scheduled", ("QUEUED",)),
    ("published", "Published", ("PUBLISHED",)),
    ("rejected", "Rejected", ("REJECTED",)),
    ("failed", "Missed / Failed", ("FAILED",)),
    ("cancelled", "Cancelled", ("CANCELLED",)),
)


def format_ist(utc_iso: Optional[str], tz_name: str = "Asia/Kolkata") -> str:
    """Convert UTC ISO string into human-readable local schedule display."""
    if not utc_iso:
        return "—"
    try:
        dt = datetime.fromisoformat(utc_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local = dt.astimezone(ZoneInfo(tz_name))
        return local.strftime("%Y-%m-%d %H:%M %Z")
    except (ValueError, KeyError):
        return str(utc_iso)


def _compute_version_diff(older_text: str, newer_text: str) -> list[dict[str, str]]:
    """Build safe structured line diff rows for Jinja2 rendering."""
    old_lines = (older_text or "").splitlines()
    new_lines = (newer_text or "").splitlines()
    rows: list[dict[str, str]] = []
    for line in difflib.ndiff(old_lines, new_lines):
        if line.startswith("? "):
            continue
        if line.startswith("- "):
            rows.append({"kind": "removed", "marker": "-", "text": line[2:]})
        elif line.startswith("+ "):
            rows.append({"kind": "added", "marker": "+", "text": line[2:]})
        else:
            rows.append({"kind": "context", "marker": " ", "text": line[2:] if len(line) >= 2 else line})
    return rows


class DashboardQueries:
    """SQLite read queries backing the approval dashboard views."""

    def __init__(self, db: Database, *, tz_name: str = "Asia/Kolkata"):
        self.db = db
        self.tz_name = tz_name

    def get_bucket_counts(self) -> dict[str, int]:
        with self.db.read() as conn:
            draft_rows = conn.execute(
                "SELECT current_state, COUNT(*) AS cnt FROM drafts GROUP BY current_state"
            ).fetchall()
            ambiguous_count = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE status = 'AMBIGUOUS_TIMEOUT'"
            ).fetchone()[0]
            publishing_count = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE status = 'PUBLISHING'"
            ).fetchone()[0]

        state_counts = {str(r["current_state"]): int(r["cnt"]) for r in draft_rows}
        total = sum(state_counts.values())
        return {
            "all": total,
            "generated": state_counts.get("GENERATED", 0),
            "ready_review": state_counts.get("HUMANIZED", 0) + state_counts.get("QUALITY_CHECKED", 0),
            "pending": state_counts.get("PENDING_APPROVAL", 0) + state_counts.get("EDITED", 0),
            "approved": state_counts.get("APPROVED", 0),
            "scheduled": state_counts.get("QUEUED", 0) + int(publishing_count),
            "published": state_counts.get("PUBLISHED", 0),
            "failed": state_counts.get("FAILED", 0),
            "ambiguous": int(ambiguous_count),
            "rejected": state_counts.get("REJECTED", 0),
            "cancelled": state_counts.get("CANCELLED", 0),
            "archived": state_counts.get("REJECTED", 0) + state_counts.get("CANCELLED", 0),
        }

    def list_drafts(self, bucket: str = "all") -> list[dict[str, Any]]:
        """Return enriched draft summaries filtered by lifecycle bucket."""
        selected = (bucket or "all").strip().lower()
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT
                    d.id, d.title, d.topic, d.source_skill, d.target_audience,
                    d.current_state, d.current_version_id, d.created_at, d.updated_at,
                    cv.version_number, cv.stage AS version_stage, cv.content_text,
                    cv.content_hash, cv.hook_text,
                    pq.id AS queue_id, pq.status AS queue_status,
                    pq.scheduled_for_utc, pq.scheduled_timezone,
                    pq.linkedin_post_urn, pq.last_error, pq.attempt_count, pq.max_attempts
                FROM drafts d
                LEFT JOIN content_versions cv ON cv.id = d.current_version_id
                LEFT JOIN publish_queue pq ON pq.id = (
                    SELECT pq2.id FROM publish_queue pq2
                    WHERE pq2.draft_id = d.id
                    ORDER BY pq2.id DESC LIMIT 1
                )
                ORDER BY d.updated_at DESC, d.id DESC
                """
            ).fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            q_status = item.get("queue_status")
            d_state = item["current_state"]

            if selected == "generated" and d_state != "GENERATED":
                continue
            elif selected == "ready_review" and d_state not in ("HUMANIZED", "QUALITY_CHECKED"):
                continue
            elif selected == "pending" and d_state not in ("PENDING_APPROVAL", "EDITED"):
                continue
            elif selected == "approved" and d_state != "APPROVED":
                continue
            elif selected == "scheduled" and not (d_state == "QUEUED" or q_status in ("QUEUED", "PUBLISHING")):
                continue
            elif selected == "published" and d_state != "PUBLISHED":
                continue
            elif selected == "failed" and d_state != "FAILED":
                continue
            elif selected == "ambiguous" and q_status != "AMBIGUOUS_TIMEOUT":
                continue
            elif selected == "rejected" and d_state != "REJECTED":
                continue
            elif selected == "cancelled" and d_state != "CANCELLED":
                continue
            elif selected == "archived" and d_state not in ("REJECTED", "CANCELLED"):
                continue

            text = item.get("content_text") or ""
            item["preview_text"] = text[:220] + ("..." if len(text) > 220 else "")
            item["scheduled_ist"] = format_ist(item.get("scheduled_for_utc"), self.tz_name)
            item["updated_ist"] = format_ist(item.get("updated_at"), self.tz_name)
            results.append(item)
        return results

    def get_draft_detail(
        self,
        draft_id: int,
        *,
        compare_v1: Optional[int] = None,
        compare_v2: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        with self.db.read() as conn:
            draft_row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft_row:
                return None

            versions = [
                dict(v)
                for v in conn.execute(
                    "SELECT * FROM content_versions WHERE draft_id = ? ORDER BY version_number DESC",
                    (draft_id,),
                ).fetchall()
            ]
            for v in versions:
                v["hashtags"] = json.loads(v.get("hashtags_json") or "[]")
                v["audit_report"] = json.loads(v.get("audit_report_json") or "{}")
                v["created_ist"] = format_ist(v.get("created_at"), self.tz_name)

            approvals = [
                dict(a)
                for a in conn.execute(
                    "SELECT * FROM approvals WHERE draft_id = ? ORDER BY id DESC",
                    (draft_id,),
                ).fetchall()
            ]
            for a in approvals:
                a["decided_ist"] = format_ist(a.get("decided_at"), self.tz_name)

            queue_rows = [
                dict(q)
                for q in conn.execute(
                    "SELECT * FROM publish_queue WHERE draft_id = ? ORDER BY id DESC",
                    (draft_id,),
                ).fetchall()
            ]
            now_utc = datetime.now(timezone.utc)
            for q in queue_rows:
                q["scheduled_ist"] = format_ist(q.get("scheduled_for_utc"), self.tz_name)
                try:
                    sched_dt = datetime.fromisoformat(q["scheduled_for_utc"])
                    if sched_dt.tzinfo is None:
                        sched_dt = sched_dt.replace(tzinfo=timezone.utc)
                    q["is_overdue"] = q.get("status") == "QUEUED" and sched_dt.astimezone(timezone.utc) <= now_utc
                except (TypeError, ValueError):
                    q["is_overdue"] = False
                q["attempts"] = [
                    dict(att)
                    for att in conn.execute(
                        "SELECT * FROM publish_attempts WHERE queue_id = ? ORDER BY attempt_number DESC",
                        (q["id"],),
                    ).fetchall()
                ]
                for att in q["attempts"]:
                    att["attempted_ist"] = format_ist(att.get("attempted_at"), self.tz_name)

        current_ver = next((v for v in versions if v["id"] == draft_row["current_version_id"]), versions[0] if versions else None)
        active_approval = next((a for a in approvals if a["is_active"] == 1 and a["decision"] == "APPROVED"), None)
        latest_queue = queue_rows[0] if queue_rows else None
        has_humanized = any(v.get("stage") == "HUMANIZED" for v in versions)
        quality_version = next((v for v in versions if v.get("stage") == "QUALITY_CHECKED"), None)
        has_quality_checked = quality_version is not None
        latest_quality_report = quality_version.get("audit_report") if quality_version else None

        by_num = {v["version_number"]: v for v in versions}
        nums_asc = sorted(by_num.keys())
        v2_obj = by_num.get(compare_v2) if compare_v2 is not None else current_ver
        if compare_v1 is not None and compare_v1 in by_num:
            v1_obj = by_num[compare_v1]
        elif len(nums_asc) >= 2:
            v1_obj = by_num[nums_asc[-2]]
        else:
            v1_obj = v2_obj

        diff_rows = (
            _compute_version_diff(v1_obj["content_text"], v2_obj["content_text"])
            if v1_obj and v2_obj
            else []
        )

        draft_dict = dict(draft_row)
        draft_dict["created_ist"] = format_ist(draft_dict.get("created_at"), self.tz_name)
        draft_dict["updated_ist"] = format_ist(draft_dict.get("updated_at"), self.tz_name)

        return {
            "draft": draft_dict,
            "current_version": current_ver,
            "versions": versions,
            "approvals": approvals,
            "active_approval": active_approval,
            "queue_items": queue_rows,
            "latest_queue": latest_queue,
            "compare_v1": v1_obj,
            "compare_v2": v2_obj,
            "diff_rows": diff_rows,
            "has_humanized": has_humanized,
            "has_quality_checked": has_quality_checked,
            "latest_quality_report": latest_quality_report,
        }

    def list_ambiguous_outcomes(self) -> list[dict[str, Any]]:
        """Return all `AMBIGUOUS_TIMEOUT` queue items with original post and attempt logs."""
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT
                    pq.*, d.title, d.topic, d.current_state AS draft_state,
                    cv.content_text, cv.content_hash, cv.version_number,
                    a.decided_by AS approved_by, a.decided_at AS approved_at
                FROM publish_queue pq
                JOIN drafts d ON d.id = pq.draft_id
                JOIN content_versions cv ON cv.id = pq.version_id
                JOIN approvals a ON a.id = pq.approval_id
                WHERE pq.status = 'AMBIGUOUS_TIMEOUT'
                ORDER BY pq.updated_at DESC, pq.id DESC
                """
            ).fetchall()
            items: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                item["scheduled_ist"] = format_ist(item.get("scheduled_for_utc"), self.tz_name)
                item["updated_ist"] = format_ist(item.get("updated_at"), self.tz_name)
                attempts = [
                    dict(att)
                    for att in conn.execute(
                        "SELECT * FROM publish_attempts WHERE queue_id = ? ORDER BY attempt_number DESC",
                        (item["id"],),
                    ).fetchall()
                ]
                for att in attempts:
                    att["attempted_ist"] = format_ist(att.get("attempted_at"), self.tz_name)
                item["attempts"] = attempts
                item["latest_attempt"] = attempts[0] if attempts else None
                items.append(item)
        return items

    def get_publishing_history_and_audit(self, *, limit: int = 100) -> dict[str, list[dict[str, Any]]]:
        with self.db.read() as conn:
            attempts = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT
                        pa.*, pq.draft_id, pq.status AS queue_status, pq.scheduled_for_utc,
                        d.title AS draft_title
                    FROM publish_attempts pa
                    JOIN publish_queue pq ON pq.id = pa.queue_id
                    JOIN drafts d ON d.id = pq.draft_id
                    ORDER BY pa.id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            ]
            for att in attempts:
                att["attempted_ist"] = format_ist(att.get("attempted_at"), self.tz_name)

            audits = []
            for a in conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall():
                row = dict(a)
                try:
                    parsed = json.loads(row.get("details_json") or "{}")
                except ValueError:
                    parsed = {}
                row["details_safe"] = json.dumps(sanitize_details(parsed), ensure_ascii=False)
                row["created_ist"] = format_ist(row.get("created_at"), self.tz_name)
                audits.append(row)

        return {"attempts": attempts, "audits": audits}
