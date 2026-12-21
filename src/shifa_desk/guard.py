"""Deterministic safety net that runs BEFORE the LLM.

Emergencies must never depend on a model deciding to call a tool.
"""
import re

from .settings import settings

_EMERGENCY = re.compile(
    r"chest pain|heart attack|can'?t breathe|cannot breathe|difficulty breathing|short(ness)? of breath|"
    r"unconscious|not breathing|severe bleeding|heavy bleeding|stroke|seizure|suicid|overdose|"
    r"seene (me|mein) dard|saans (nahi|nahin|ruk|phool)|behosh|be-?hosh|khoon (band )?nahi|zehar|"
    r"سینے میں درد|سانس|بے ہوش|خودکشی",
    re.IGNORECASE,
)


def is_emergency(text: str) -> bool:
    return bool(_EMERGENCY.search(text))


def emergency_reply() -> str:
    return (
        f"This sounds like it could be an emergency. Please call {settings.emergency_number} "
        "or go to the nearest emergency room right now. I'm alerting our clinic staff as well."
    )
