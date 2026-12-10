"""Entropy helpers for the masker. Pure functions."""

import math
import re
from collections import Counter

# Candidate tokens for entropy detection: long runs of base64 / base64url characters.
CANDIDATE = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
# MD5, SHA-1, SHA-256 hex digests are content hashes and commit ids, not secrets. Known limit,
# documented in docs/masking.md: a bare hex secret is only caught when it follows a key name.
_HASH_LENGTHS = {32, 40, 64}
_HEX = re.compile(r"[0-9a-fA-F]+")
# Bits per character above which a mixed-class token is treated as a secret.
ENTROPY_THRESHOLD = 4.0


def shannon_entropy(token: str) -> float:
    """Shannon entropy in bits per character; 0.0 for the empty string."""
    if not token:
        return 0.0
    n = len(token)
    return -sum((c / n) * math.log2(c / n) for c in Counter(token).values())


def looks_like_secret(token: str) -> bool:
    """High-entropy, mixed-class token that is not a plain hash digest."""
    if len(token) in _HASH_LENGTHS and _HEX.fullmatch(token):
        return False
    has_digit = any(ch.isdigit() for ch in token)
    has_lower = any(ch.islower() for ch in token)
    has_upper = any(ch.isupper() for ch in token)
    # An identifier such as getCustomerAccountBalance has no digits; a path-like token has dashes
    # between words. Both are common in source and are not secrets.
    if not (has_digit and (has_lower or has_upper)):
        return False
    return shannon_entropy(token) >= ENTROPY_THRESHOLD
