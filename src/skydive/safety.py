# -*- coding: utf-8 -*-
"""
Safety guardrails for Skydive desktop actions.
"""

from __future__ import annotations

import re


class StarkSafetyGuardrails:
    """Blocks obviously destructive shell or database patterns before execution."""

    DESTRUCTIVE_PATTERNS = [
        r"\brm\s+-[rf]",
        r"del\s+/\w+",
        r"rmdir\s+/[sS]",
        r"format\s+[c-z]:",
        r"drop\s+table",
        r"format\s+disk",
    ]

    @staticmethod
    def inspect_action(action_type: str, params: dict) -> bool:
        """Inspect action parameters for destructive system operations."""
        payload_str = str(params).lower()
        for pattern in StarkSafetyGuardrails.DESTRUCTIVE_PATTERNS:
            if re.search(pattern, payload_str):
                return False
        return True
