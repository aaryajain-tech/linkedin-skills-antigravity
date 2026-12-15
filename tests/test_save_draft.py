"""Stdlib-only offline tests for scripts/save_draft.py (Chat-to-Dashboard bridge)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from scripts import save_draft

ROOT = Path(__file__).resolve().parents[1]


class TestSaveDraftBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "bridge.db"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_saves_three_version_chain_strictly_at_pending_approval(self) -> None:
        final_text = "First line.\r\n\r\nSecond line with concrete receipt: 42ms latency drop."
        res = save_draft.save_pending_draft(
            db_path=self.db_path,
            title="Meetup Recap",
            topic="Distributed Systems",
            source_skill="linkedin-post-writer",
            target_audience="Backend engineers",
            initial_text="Rough initial draft.",
            content_text=final_text,
            hook_text="42ms latency drop in 20 lines of code.",
            cta_text="What bottleneck surprised you this quarter?",
            hashtags=["#Backend", "#Systems"],
            audit_report={"passed": True, "score": 9},
        )
        self.assertEqual(res["state"], "PENDING_APPROVAL")
        expected_hash = hashlib.sha256(
            "First line.\n\nSecond line with concrete receipt: 42ms latency drop.".encode("utf-8")
        ).hexdigest()
        self.assertEqual(res["content_hash"], expected_hash)

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            tables = sorted(
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            )
            self.assertEqual(
                tables,
                [
                    "approvals",
                    "audit_log",
                    "content_versions",
                    "drafts",
                    "oauth_connections",
                    "publish_attempts",
                    "publish_queue",
                ],
            )
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (res["draft_id"],)).fetchone()
            self.assertEqual(draft["current_state"], "PENDING_APPROVAL")
            self.assertEqual(draft["current_version_id"], res["version_id"])

            versions = conn.execute(
                "SELECT version_number, stage, content_hash FROM content_versions WHERE draft_id = ? ORDER BY version_number",
                (res["draft_id"],),
            ).fetchall()
            self.assertEqual(
                [(v["version_number"], v["stage"]) for v in versions],
                [(1, "GENERATED"), (2, "HUMANIZED"), (3, "QUALITY_CHECKED")],
            )
            self.assertEqual(versions[2]["content_hash"], expected_hash)

            # Bridge must never create approvals or queue rows
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM publish_queue").fetchone()[0], 0)
        finally:
            conn.close()

    def test_rejects_empty_overlong_and_unresolved_placeholders(self) -> None:
        with self.assertRaises(save_draft.SaveDraftError):
            save_draft.save_pending_draft(db_path=self.db_path, content_text="   ")

        with self.assertRaises(save_draft.SaveDraftError):
            save_draft.save_pending_draft(
                db_path=self.db_path,
                content_text="x" * (save_draft.MAX_POST_LENGTH + 1),
            )

        with self.assertRaises(save_draft.SaveDraftError):
            save_draft.save_pending_draft(
                db_path=self.db_path,
                content_text="Attended meetup. [MY TAKE] was the biggest surprise.",
            )

        allowed = save_draft.save_pending_draft(
            db_path=self.db_path,
            content_text="Attended meetup. [MY TAKE] was the biggest surprise.",
            allow_placeholders=True,
        )
        self.assertEqual(allowed["state"], "PENDING_APPROVAL")

    def test_cli_from_content_file_and_json_output(self) -> None:
        draft_file = Path(self._tmpdir.name) / "draft.txt"
        draft_file.write_text("Won 1st place at the robotics hackathon with 0.3s latency.", encoding="utf-8")

        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "save_draft.py"),
                "--db-path",
                str(self.db_path),
                "--title",
                "Hackathon Win",
                "--topic",
                "Robotics",
                "--content-file",
                str(draft_file),
                "--hashtags",
                "#Robotics,#Engineering",
                "--audit-summary",
                "9-point audit passed",
                "--json",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["state"], "PENDING_APPROVAL")
        self.assertEqual(payload["draft_id"], 1)


if __name__ == "__main__":
    unittest.main()
