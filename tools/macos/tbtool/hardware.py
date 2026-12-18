"""Immutable hardware support facts; user configuration may only narrow them."""
from __future__ import annotations

from typing import Iterable

# These are the only RA8P1 targets the toolkit was written and validated for.
# ALLOWED_TARGETS in config/local.env may select a subset but cannot expand this.
SUPPORTED_TARGETS = ("r7ka8p1jf", "r7ka8p1kf")


def restrict_targets(configured: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (allowed, ignored) where allowed is the configured subset of SUPPORTED_TARGETS."""
    allowed: list[str] = []
    ignored: list[str] = []
    for target in configured:
        if target in SUPPORTED_TARGETS:
            if target not in allowed:
                allowed.append(target)
        else:
            ignored.append(target)
    return tuple(allowed), tuple(ignored)
