"""Draft presentation helpers.

All skills in this toolkit are strictly draft-only: they produce polished
content for manual review and copy-paste by the user, with zero automated
publishing or external API calls.
"""
from __future__ import annotations

from typing import Optional


def render_approval_card(
    *,
    kind: str,  # "post" | "comment" | "reply" | "repost"
    preview_text: str,
    char_count: Optional[int] = None,
    extra_context: Optional[dict] = None,
) -> str:
    """Format a standardized draft review block for the user.

    Contains:
    - Draft type (post / comment / reply / repost)
    - Character count and full draft text
    - Optional context (hook, CTA, hashtags, quality assessment, etc.)
    - Clear manual-review reminder (no automated publishing)
    """
    lines = [f"## Draft ready for review — {kind}", ""]
    if char_count is None:
        char_count = len(preview_text)
    lines.append(f"**Chars:** {char_count}")
    lines.append("")
    lines.append("**Draft:**")
    lines.append("")
    for pl in preview_text.splitlines() or [""]:
        lines.append(f"> {pl}")
    lines.append("")
    if extra_context:
        lines.append("**Notes:**")
        for k, v in extra_context.items():
            lines.append(f"- **{k}**: {v}")
        lines.append("")
    lines.append("Review, edit if needed, and copy-paste manually into LinkedIn.")
    return "\n".join(lines)
