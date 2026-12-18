"""Reversible redaction of personal data before text leaves the server for a hosted AI provider.

Emails, phone numbers, IBANs, payment card numbers and US social security numbers are replaced by placeholders such
as [EMAIL_1]. The provider only sees the placeholders; the router puts the real values back into its reply.
"""

import re
from dataclasses import dataclass, field

_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
_CARD = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")
_SSN = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
_PHONE = re.compile(r"(?<![\w-])(?:\+\d{1,3}[ .-]?)?(?:\(\d{1,4}\)[ .-]?)?\d{2,4}(?:[ .-]\d{2,5}){1,4}(?![\w-])")
_DATE_LIKE = re.compile(r"^\d{4}[-./]\d{1,2}[-./]\d{1,2}$|^\d{1,2}[-./]\d{1,2}[-./]\d{2,4}$")
_PLACEHOLDER = re.compile(r"\[(?:EMAIL|PHONE|IBAN|CARD|SSN)_\d+\]")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def _is_phone(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    if not 9 <= len(digits) <= 15 or _DATE_LIKE.match(value.strip()):
        return False
    # A phone number has separators or a leading +; a bare run of digits is more likely an ID or amount.
    return value.startswith("+") or bool(re.search(r"[ ().-]", value))


@dataclass
class Redaction:
    text: str
    values: dict[str, str] = field(default_factory=dict)  # placeholder -> original

    def restore(self, text: str) -> str:
        if not self.values:
            return text
        return _PLACEHOLDER.sub(lambda m: self.values.get(m.group(0), m.group(0)), text)


def redact(text: str) -> Redaction:
    seen: dict[tuple[str, str], str] = {}
    counts: dict[str, int] = {}
    values: dict[str, str] = {}

    def placeholder(kind: str, original: str) -> str:
        key = (kind, original)
        if key not in seen:
            counts[kind] = counts.get(kind, 0) + 1
            seen[key] = f"[{kind}_{counts[kind]}]"
            values[seen[key]] = original
        return seen[key]

    def sub(kind: str, pattern: re.Pattern[str], keep=lambda v: True):
        nonlocal text
        text = pattern.sub(lambda m: placeholder(kind, m.group(0)) if keep(m.group(0)) else m.group(0), text)

    sub("EMAIL", _EMAIL)
    sub("IBAN", _IBAN)
    sub("SSN", _SSN)
    sub("CARD", _CARD, lambda v: _luhn(re.sub(r"\D", "", v)))
    sub("PHONE", _PHONE, _is_phone)
    return Redaction(text, values)
