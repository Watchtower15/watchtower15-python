"""UTF-8 limits of the log publisher (Plan WT15-SDK-00014 D16): a string's lone surrogates become U+FFFD and it is cut at a byte limit on a character boundary."""

from __future__ import annotations


def scrub(text: str) -> str:
    """The text with each lone surrogate replaced by U+FFFD (a string holding one cannot be encoded as UTF-8)."""
    return "".join("�" if 0xD800 <= ord(c) <= 0xDFFF else c for c in text)


def cut(text: str, max_bytes: int) -> str:
    """The text scrubbed and cut to at most `max_bytes` UTF-8 bytes, never inside a character."""
    clean = scrub(text)
    raw = clean.encode("utf-8")
    if len(raw) <= max_bytes:
        return clean
    return raw[:max_bytes].decode("utf-8", "ignore")
