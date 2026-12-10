"""mask_text: the one place secrets are removed (BR-SEC-01, BR-IN-05, spec FR-2).

Pure and synchronous. Fails closed: a bad input type raises, and nothing is caught and ignored.
Masked text keeps the same number of lines, so line numbers and evidence ranges still line up.
"""

import re
from collections import Counter
from dataclasses import dataclass

from services.api.models.runs import MaskingEvent

from .entropy import CANDIDATE, looks_like_secret
from .patterns import RULES

PLACEHOLDER = "[MASKED:{type}]"
_PLACEHOLDER_RE = re.compile(r"\[MASKED:[a-z_]+\]")
HIGH_ENTROPY = "high_entropy"


@dataclass(frozen=True)
class MaskResult:
    """Masked text plus events: type and count only, never a value (BR-SEC-01)."""

    text: str
    events: tuple[MaskingEvent, ...]


def _placeholder(kind: str, original: str) -> str:
    # Keep the line count: a multi-line secret (private key) becomes one placeholder plus newlines.
    return PLACEHOLDER.format(type=kind) + "\n" * original.count("\n")


def mask_text(text: str) -> MaskResult:
    """Replace secrets in text with [MASKED:<type>] and report what was masked."""
    if not isinstance(text, str):
        raise TypeError("mask_text requires str")
    counts: Counter[str] = Counter()

    for rule in RULES:

        def substitute(match: re.Match[str], kind: str = rule.type, group: int = rule.group) -> str:
            secret = match.group(group)
            if _PLACEHOLDER_RE.fullmatch(secret):
                return match.group(0)  # already masked: stay idempotent
            counts[kind] += 1
            start, end = match.span(group)
            whole = match.group(0)
            offset = match.start()
            return whole[: start - offset] + _placeholder(kind, secret) + whole[end - offset :]

        text = rule.pattern.sub(substitute, text)

    def mask_entropy(match: re.Match[str]) -> str:
        token = match.group(0)
        if not looks_like_secret(token):
            return token
        counts[HIGH_ENTROPY] += 1
        return _placeholder(HIGH_ENTROPY, token)

    text = CANDIDATE.sub(mask_entropy, text)
    events = tuple(MaskingEvent(type=kind, count=n) for kind, n in sorted(counts.items()))
    return MaskResult(text=text, events=events)
