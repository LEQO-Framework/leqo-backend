"""
Parser for the start angles of QAOA and VQE.
"""

import math


def parse_angles(value: str) -> list[float]:
    """Parses angles like 0.5,0.2 or [0.5,0.2]."""
    text = value.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    if not text:
        return []
    message = f"'{value}' is not a list of angles like 0.5,0.2."
    try:
        angles = [float(x) for x in text.split(",")]
    except ValueError as exc:
        raise ValueError(message) from exc
    if not all(math.isfinite(angle) for angle in angles):
        raise ValueError(message)
    return angles
