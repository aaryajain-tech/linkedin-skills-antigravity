"""Shared local helpers for LinkedIn AI Content & Marketing Toolkit.

Pure Python standard library only. No network calls, no external API clients,
no automated publishing. Every workflow is draft-only for manual user review.
"""
from __future__ import annotations

import codecs
import sys

from .approval import render_approval_card
from . import grounding, judge, memory, voice_stats


def utf8_stdio() -> None:
    """Make stdout and stderr UTF-8 when they are not already (e.g. Windows pipes)."""
    for stream in (sys.stdout, sys.stderr):
        encoding = getattr(stream, "encoding", None)
        if encoding and hasattr(stream, "reconfigure") and codecs.lookup(encoding).name != "utf-8":
            stream.reconfigure(encoding="utf-8")


utf8_stdio()

__all__ = [
    "render_approval_card",
    "grounding",
    "judge",
    "memory",
    "voice_stats",
    "utf8_stdio",
]
