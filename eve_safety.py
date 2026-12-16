# File: eve_safety.py
import re

class StarkSafetyGuardrails:
    DESTRUCTIVE_PATTERNS = [
        r"\brm\s+-[rf]", r"del\s+/\w+", r"rmdir\s+/[sS]", 
        r"format\s+[c-z]:", r"drop\s+table", r"format\s+disk"
    ]

    @staticmethod
    def inspect_action(action_type: str, params: dict) -> bool:
        """Inspects action parameters for destructive system operations."""
        payload_str = str(params).lower()
        for pattern in StarkSafetyGuardrails.DESTRUCTIVE_PATTERNS:
            if re.search(pattern, payload_str):
                print(f"🛑 [Safety Interlock] Destructive command blocked by safety rule: {pattern}")
                return False
        return True