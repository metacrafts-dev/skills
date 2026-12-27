"""Secret detection, denied paths and identifier slugs."""
import fnmatch
import math
import re
import unicodedata
from collections import Counter

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_GITHUB = re.compile(r"\b(?:ghp_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,})\b")
_SK = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
_AWS = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_SLACK = re.compile(r"\bxox[bap]-[A-Za-z0-9-]{6,}\b")
_TELEGRAM = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}")
_CREDENTIAL = re.compile(r"(?i)(?:password|token|secret|api_key)\s*[:=]\s*(\S{16,})")

_DENY_WORDS = ("secret", "credential", "password", "id_rsa", ".pem", ".key", ".p12")


def _entropy(value):
    if not value:
        return 0.0
    total = len(value)
    return -sum((n / total) * math.log2(n / total) for n in Counter(value).values())


def looks_secret(text):
    if not isinstance(text, str) or not text:
        return None
    if _PRIVATE_KEY.search(text):
        return "private key header"
    if _GITHUB.search(text):
        return "github token"
    if _SK.search(text):
        return "sk- token"
    if _AWS.search(text):
        return "aws key"
    if _SLACK.search(text):
        return "slack token"
    if _TELEGRAM.search(text):
        return "telegram token"
    if _JWT.search(text):
        return "jwt"
    for match in _CREDENTIAL.finditer(text):
        if _entropy(match.group(1)) >= 3.5:
            return "credential"
    return None


def denied(path, extra=None):
    raw = str(path).replace("\\", "/")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    for part in parts:
        low = part.lower()
        if low == ".env" or low.startswith(".env"):
            return True
        if any(word in low for word in _DENY_WORDS):
            return True
    if extra:
        if isinstance(extra, str):
            extra = [extra]
        candidates = [raw] + parts
        for pattern in extra:
            for candidate in candidates:
                if fnmatch.fnmatch(candidate, str(pattern)):
                    return True
    return False


def ident(text):
    normal = unicodedata.normalize("NFKD", str(text))
    ascii_text = normal.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug[:48].strip("-")
