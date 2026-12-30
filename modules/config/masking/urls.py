"""Masking the credentials inside a string, in a URL or out of one (CFG-19, CFG-22)."""

from __future__ import annotations

import re
import string

# A URL inside a string: its scheme and what follows to whitespace or the next scheme.
# Everything from "://" to the segment's last "@" is userinfo, so a "/", "?" or "#" in a
# password can't end it early, and an "@" in a path masks the host too: over-masked is
# safe, leaked is not. The "@" may be spelt "%40", matched as text and never decoded,
# so a password holding "%2540" is cut whole at the real separator after it. The scan
# walks the "://" marks with str.find, so it is linear in the string; a regex over a
# long run of scheme characters is quadratic.
_SCHEME_CHARS = frozenset(string.ascii_letters + string.digits + "+.-")
# Where userinfo may end: an "@", however it is spelt.
_SEPARATOR = re.compile(r"@|%40")
_SPACE = re.compile(r"\s")
# A query value named username, token, or ending in password: the store's rule, and
# the common names of a key, a bearer token and a signed URL's signature (CFG-22).
_SECRET_QUERY = re.compile(
    r"(?i)([?&](?:[^&=#]*password|token|username|access_token|api_key|key|sig)=)[^&#]*"
)
# A path segment after a /token/ or /key/ segment, run to the next "/", "?", "#",
# quote or bracket; it is masked when it is long and holds a letter and a digit.
_PATH_TOKEN = re.compile(r"(?i)(?<=/)((?:token|key)/)([^/?#\s'\"<>()\[\]{}]{16,})")
_LETTER = re.compile(r"[A-Za-z]")
_DIGIT = re.compile(r"\d")
# A Telegram-style bot token as a whole path segment: bot<digits>:<secret>.
_BOT_TOKEN = re.compile(r"(?<=/)bot\d+:[\w-]{20,}(?=[/?#\s'\"<>()\[\]{}]|$)")
# user:password@host with no scheme: the user starts a word, the host ends one, an
# optional port and a sentence's "." or ":" after it.
_BARE_USERINFO = re.compile(
    r"(?<![\w.~%+:@/-])([\w.~%+-]+):[^\s/@'\"]+@"
    r"(?=[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*(?::\d{1,5})?[.:]?(?:[\s/,;)\]}>'\"]|$))"
)
# Schemes whose address is local@host, so "mailto:bob@example.com" is no credential.
_MAIL_SCHEMES = frozenset({"mailto", "sip", "sips", "xmpp"})
# A bearer token anywhere: the word Bearer, whitespace and a long token68 credential.
_BEARER = re.compile(r"(?i)\b(bearer\s+)[\w.~+/-]{16,}=*")


def _schemes(text: str) -> list[tuple[int, int]]:
    """Where each ``scheme://`` starts and where its ``://`` sits, in one pass."""
    found, sep = [], text.find("://")
    while sep != -1:
        start = sep
        while start and text[start - 1] in _SCHEME_CHARS:
            start -= 1
        while start < sep and text[start] not in string.ascii_letters:
            start += 1
        if start < sep:
            found.append((start, sep))
        sep = text.find("://", sep + 3)
    return found


def _last_separator(text: str) -> re.Match[str] | None:
    """Where userinfo in ``text`` would end: its last ``@`` or ``%40``, or ``None``."""
    found = list(_SEPARATOR.finditer(text))
    return found[-1] if found else None


def _path_token(match: re.Match[str]) -> str:
    """A ``/token/`` or ``/key/`` segment's value as ``***``, when it looks like one."""
    value = match[2]
    if _LETTER.search(value) and _DIGIT.search(value):
        return match[1] + "***"
    return match[0]


def _bare_userinfo(match: re.Match[str]) -> str:
    """A schemeless ``user:password@`` as ``***@``, but a ``mailto:local@`` as it is."""
    return match[0] if match[1].lower() in _MAIL_SCHEMES else "***@"


def _bare_masked(text: str) -> str:
    """Text outside every ``scheme://`` segment, its ``user:password@host`` masked."""
    return _BARE_USERINFO.sub(_bare_userinfo, text) if "@" in text else text


def _userinfo_masked(text: str) -> str:
    """``text`` with every credential CFG-19 and CFG-22 name written as ``***``, and
    nothing else changed.

    Each string is searched on its own: a URL may sit anywhere in it, as in
    ``--proxy-server=http://u:p@proxy:3128``. Userinfo ends at the last ``@`` or
    ``%40``, matched as text with no escape decoded, and is written ``***@``. In a URL,
    a secret query value and a token in its path are masked too; outside every URL, a
    schemeless ``user:password@host``; and anywhere, a ``Bearer`` token.
    """
    schemes = _schemes(text)
    out, at = [], 0
    for i, (start, sep) in enumerate(schemes):
        limit = schemes[i + 1][0] if i + 1 < len(schemes) else len(text)
        space = _SPACE.search(text, sep + 3, limit)
        end = space.start() if space else limit
        rest = text[sep + 3 : end]
        last = _last_separator(rest)
        if last is not None:
            rest = "***@" + rest[last.end() :]
        rest = _SECRET_QUERY.sub(r"\1***", rest)
        rest = _PATH_TOKEN.sub(_path_token, rest)
        rest = _BOT_TOKEN.sub("bot***", rest)
        out += [_bare_masked(text[at:start]), text[start : sep + 3], rest]
        at = end
    return _BEARER.sub(r"\1***", "".join([*out, _bare_masked(text[at:])]))
