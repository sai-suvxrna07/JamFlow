"""Sanitize and inspect API secrets without ever logging or returning the secret itself."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Zero-width / bidi / BOM / soft-hyphen / C0+C1 controls that break HTTP headers.
_UNSAFE_CHAR_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]"
)
_SMART_QUOTES = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u00ab": '"',
        "\u00bb": '"',
    }
)
_BEARER_PREFIX_RE = re.compile(r"^(?:bearer|token)\s+", re.IGNORECASE)
_ASCII_PRINTABLE_RE = re.compile(r"^[\x20-\x7e]+$")

_OPENAI_PREFIXES = ("sk-proj-", "sk-svcacct-", "sk-")
_GEMINI_PREFIX = "AIza"
_ELEVEN_PREFIXES = ("sk_", "xi_")


@dataclass(frozen=True)
class SecretSanitizeReport:
    """Metadata about cleaning an API secret. Never contains the secret value."""

    chars_removed: int = 0
    had_wrapping_quotes: bool = False
    had_bearer_prefix: bool = False
    had_non_ascii: bool = False
    had_control_or_zero_width: bool = False
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class ApiKeyShape:
    """Safe shape summary for Test AI Keys / diagnostics."""

    length: int
    prefix: str
    well_formed: bool
    chars_removed: int = 0
    issues: tuple[str, ...] = field(default_factory=tuple)


def sanitize_api_secret(value: object) -> tuple[str | None, SecretSanitizeReport]:
    """Return a header-safe secret and a report of what was scrubbed.

    Handles common Render paste mistakes: wrapping quotes, smart quotes, a pasted
    ``Bearer `` prefix, newlines, zero-width characters, and other non-ASCII bytes
    that trigger ``httpx.LocalProtocolError: Illegal header value``.
    """
    if value is None:
        return None, SecretSanitizeReport()
    if not isinstance(value, str):
        return None, SecretSanitizeReport(issues=("non_string",))

    original = value
    issues: list[str] = []
    had_quotes = False
    had_bearer = False
    had_control = bool(_UNSAFE_CHAR_RE.search(original))
    had_non_ascii = any(ord(ch) > 127 for ch in original)

    text = original.translate(_SMART_QUOTES)
    text = _UNSAFE_CHAR_RE.sub("", text)
    text = text.strip()

    while len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        had_quotes = True
        text = text[1:-1].strip()

    bearer_match = _BEARER_PREFIX_RE.match(text)
    if bearer_match:
        had_bearer = True
        text = text[bearer_match.end() :].strip()
        while len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
            had_quotes = True
            text = text[1:-1].strip()

    # HTTP header values must be ASCII; drop anything else that survived.
    ascii_only = "".join(ch for ch in text if 32 <= ord(ch) <= 126)
    if ascii_only != text:
        had_non_ascii = True
        text = ascii_only.strip()

    if had_quotes:
        issues.append("had_wrapping_quotes")
    if had_bearer:
        issues.append("had_bearer_prefix")
    if had_control:
        issues.append("had_control_or_zero_width")
    if had_non_ascii:
        issues.append("had_non_ascii")
    if original != text and "leading_or_trailing_whitespace" not in issues:
        if original.strip() != original or "\n" in original or "\r" in original:
            issues.append("had_whitespace_or_newlines")

    chars_removed = max(0, len(original) - len(text))
    if not text:
        return None, SecretSanitizeReport(
            chars_removed=chars_removed,
            had_wrapping_quotes=had_quotes,
            had_bearer_prefix=had_bearer,
            had_non_ascii=had_non_ascii,
            had_control_or_zero_width=had_control,
            issues=tuple(issues) if issues else ("empty_after_sanitize",),
        )

    return text, SecretSanitizeReport(
        chars_removed=chars_removed,
        had_wrapping_quotes=had_quotes,
        had_bearer_prefix=had_bearer,
        had_non_ascii=had_non_ascii,
        had_control_or_zero_width=had_control,
        issues=tuple(issues),
    )


def _detect_prefix(key: str) -> str:
    lower = key.lower()
    for prefix in _OPENAI_PREFIXES:
        if lower.startswith(prefix):
            return prefix.rstrip("-") if prefix.startswith("sk-") else prefix
    if key.startswith(_GEMINI_PREFIX):
        return _GEMINI_PREFIX
    for prefix in _ELEVEN_PREFIXES:
        if lower.startswith(prefix):
            return prefix.rstrip("_")
    if len(key) >= 3:
        return key[:3] + "…"
    return "unknown"


def inspect_api_key_shape(
    value: object,
    *,
    expected: str = "openai",
) -> ApiKeyShape:
    """Describe key shape for diagnostics. Never returns the secret."""
    cleaned, report = sanitize_api_secret(value)
    if not cleaned:
        return ApiKeyShape(
            length=0,
            prefix="missing",
            well_formed=False,
            chars_removed=report.chars_removed,
            issues=report.issues or ("missing",),
        )

    prefix = _detect_prefix(cleaned)
    issues = list(report.issues)
    well_formed = True

    if not _ASCII_PRINTABLE_RE.match(cleaned):
        well_formed = False
        issues.append("non_printable_ascii")

    if expected == "openai":
        if not cleaned.lower().startswith("sk-"):
            well_formed = False
            issues.append("unexpected_prefix")
        if len(cleaned) < 20:
            well_formed = False
            issues.append("too_short")
        # Project keys are often 100+ chars; classic user keys ~51. Soft upper bound only.
        if len(cleaned) > 512:
            well_formed = False
            issues.append("too_long")
    elif expected == "gemini":
        if not cleaned.startswith(_GEMINI_PREFIX):
            well_formed = False
            issues.append("unexpected_prefix")
        if len(cleaned) < 20:
            well_formed = False
            issues.append("too_short")
    elif expected == "elevenlabs":
        if not cleaned.lower().startswith(("sk_", "xi_")):
            # ElevenLabs accepts several formats; only flag empty/short.
            if len(cleaned) < 16:
                well_formed = False
                issues.append("too_short")

    return ApiKeyShape(
        length=len(cleaned),
        prefix=prefix,
        well_formed=well_formed,
        chars_removed=report.chars_removed,
        issues=tuple(dict.fromkeys(issues)),
    )


def build_openai_headers(
    api_key: str,
    *,
    org_id: str | None = None,
    project_id: str | None = None,
) -> dict[str, str]:
    """Build OpenAI request headers. Key must already be sanitized."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if org_id:
        headers["OpenAI-Organization"] = org_id
    if project_id:
        headers["OpenAI-Project"] = project_id
    return headers
