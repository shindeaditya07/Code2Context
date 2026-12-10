"""Secret patterns, most specific first (BR-SEC-01, BR-IN-05).

Each rule masks one capture group (0 = the whole match). Quantifiers are bounded so no pattern
backtracks badly on hostile input (the target is untrusted data).
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    type: str
    pattern: re.Pattern[str]
    group: int = 0


_KEY_NAMES = (
    r"password|passwd|pwd|passphrase|secret|client[_-]?secret|api[_-]?key|apikey|"
    r"access[_-]?key|secret[_-]?key|auth[_-]?token|access[_-]?token|private[_-]?key|token"
)
# key = "quoted value"  or  key: 'quoted value'
_QUOTED_ASSIGNMENT = (
    rf"(?i)\b(?:[\w.-]{{0,40}}[_.-])?(?:{_KEY_NAMES})\b\s*[:=]\s*[\"']([^\"'\r\n]{{4,200}})[\"']"
)
# setPassword("literal"), setApiKey('literal')
_SETTER_LITERAL = rf"(?i)\bset(?:{_KEY_NAMES})\s*\(\s*[\"']([^\"'\r\n]{{4,200}})[\"']\s*\)"
# ;password=value or ?pwd=value inside a connection string
_CONNECTION_PARAM = r"(?i)[;?&](?:password|pwd)=([^;&\s\"']{1,200})"
# key=value in .properties / yaml / connection strings. The value stops at whitespace or a quote or
# a delimiter, and must not be followed by ';', ')' or '(' (that is Java code, not a literal).
_PLAIN_ASSIGNMENT = (
    rf"(?i)\b(?:[\w.-]{{0,40}}[_.-])?(?:{_KEY_NAMES})\b[ \t]*[:=][ \t]*"
    r"([^\s\"'(),;{}<>&\[\]]{4,200}+)(?![;()])"
)

RULES: tuple[Rule, ...] = (
    Rule(
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----"
            r"(?:.*?-----END [A-Z ]{0,30}PRIVATE KEY-----|.*\Z)",
            re.DOTALL,
        ),
    ),
    Rule("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    Rule(
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
    ),
    Rule("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,200}\b")),
    Rule("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    Rule(
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,2000}\.eyJ[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{0,2000}"),
    ),
    Rule("bearer_token", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{16,2000})"), group=1),
    # scheme://user:password@host
    Rule(
        "url_credentials",
        re.compile(r"\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@\"']{1,100}:([^\s@/\"']{1,200})@"),
        group=1,
    ),
    # jdbc:oracle:thin:user/password@host
    Rule(
        "jdbc_credentials",
        re.compile(r"(?i)\bjdbc:[a-z0-9]{1,20}:[a-z]{0,20}:?[^\s/@\"']{1,100}/([^\s@\"']{1,200})@"),
        group=1,
    ),
    Rule("credential_assignment", re.compile(_CONNECTION_PARAM), group=1),
    Rule("credential_assignment", re.compile(_SETTER_LITERAL), group=1),
    Rule("credential_assignment", re.compile(_QUOTED_ASSIGNMENT), group=1),
    Rule("credential_assignment", re.compile(_PLAIN_ASSIGNMENT), group=1),
)
