from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse


# Hebrew niqqud / cantillation marks range
_NIQQUD_RE = re.compile(r"[\u0591-\u05C7]")
# Geresh, gershayim, quotes, apostrophes
_QUOTES_RE = re.compile(r"[\"'`´’‘״׳”“]")
# Separators to collapse into space
_SEP_RE = re.compile(r"[-_/\\|•·,:;()\[\]{}!?+]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_HEBREW_CHAR_RE = re.compile(r"[\u05D0-\u05EA]")
_LATIN_CHAR_RE = re.compile(r"[a-zA-Z]")

# Common Hebrew prefixes (in/the/to/from/and) stripped for dual indexing
_HEBREW_PREFIXES = ("וה", "וב", "ול", "ומ", "מה", "שה", "כש", "ב", "ל", "ה", "מ", "ו", "כ", "ש")

# Common retail suffixes that add noise during merchant canonicalization
_NOISE_SUFFIXES = (
    "בעמ",
    "בע\"מ",
    "ישראל",
    "israel",
    "ltd",
    "inc",
    "co il",
    "online",
    "אונליין",
    "אתר",
    "סניפים",
    "רשת",
)

# Simple phonetic Hebrew -> Latin map for fallback cross-script matching
_HE_TO_LATIN = {
    "א": "a", "ב": "b", "ג": "g", "ד": "d", "ה": "h", "ו": "o",
    "ז": "z", "ח": "h", "ט": "t", "י": "i", "כ": "k", "ך": "k",
    "ל": "l", "מ": "m", "ם": "m", "נ": "n", "ן": "n", "ס": "s",
    "ע": "a", "פ": "p", "ף": "f", "צ": "ts", "ץ": "ts", "ק": "k",
    "ר": "r", "ש": "sh", "ת": "t",
}


def normalize_text(text: str | None) -> str:
    """Deterministic Hebrew + English normalizer for indexing & matching."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = _NIQQUD_RE.sub("", s)
    # Collapse common currency symbols consistently
    s = s.replace("₪", " שח ").replace('ש"ח', " שח ").replace("ש״ח", " שח ")
    # Remove geresh/apostrophes inside words (e.g. מקדונלד'ס -> מקדונלדס, McDonald's -> mcdonalds)
    s = _QUOTES_RE.sub("", s)
    s = _SEP_RE.sub(" ", s)
    s = s.lower()
    s = _MULTI_SPACE_RE.sub(" ", s).strip()
    return s


def normalize_merchant_key(name: str | None) -> str:
    """Tighter normalizer specifically for merchant identity keys."""
    s = normalize_text(name)
    if not s:
        return ""
    tokens = s.split()
    cleaned: list[str] = []
    for tok in tokens:
        if tok in _NOISE_SUFFIXES:
            continue
        cleaned.append(tok)
    return " ".join(cleaned) if cleaned else s


def strip_hebrew_prefix(token: str) -> str | None:
    """Return prefix-stripped variant for Hebrew tokens >= 4 chars."""
    if len(token) < 4 or not _HEBREW_CHAR_RE.search(token):
        return None
    for pref in _HEBREW_PREFIXES:
        if token.startswith(pref) and len(token) - len(pref) >= 3:
            return token[len(pref):]
    return None


def expand_fts_tokens(text: str | None) -> str:
    """
    Build an FTS5-friendly string containing normalized tokens plus
    Hebrew prefix-stripped variants so 'בקסטרו' matches 'קסטרו'.
    """
    norm = normalize_text(text)
    if not norm:
        return ""
    tokens = norm.split()
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if tok not in seen:
            out.append(tok)
            seen.add(tok)
        stripped = strip_hebrew_prefix(tok)
        if stripped and stripped not in seen:
            out.append(stripped)
            seen.add(stripped)
    return " ".join(out)


def extract_root_domain(url: str | None) -> str | None:
    """Extract normalized root domain (e.g. 'https://www.castro.com/he' -> 'castro.com')."""
    if not url:
        return None
    u = url.strip()
    if not u:
        return None
    if "://" not in u:
        u = "https://" + u
    try:
        host = (urlparse(u).hostname or "").lower().strip(".")
    except ValueError:
        return None
    if not host or "." not in host:
        return None
    for prefix in ("www.", "m.", "shop.", "store.", "online.", "il."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    # Filter out generic aggregators / social domains that are NOT unique merchant identifiers
    generic_hosts = {
        "facebook.com", "instagram.com", "tiktok.com", "youtube.com",
        "hvr.co.il", "htzone.co.il", "max.co.il", "isracard.co.il",
        "cal-online.co.il", "cal-store.co.il", "diners-store.co.il",
        "paisplus.co.il", "hot.co.il", "yoter.co.il", "hi-mami.com",
        "buyme.co.il", "tovplus.org.il", "hist.org.il", "behatsdaa.org.il",
        "bit.ly", "linktr.ee", "wa.me", "google.com", "waze.com",
    }
    if host in generic_hosts:
        return None
    return host


def hebrew_to_latin_phonetic(text: str) -> str:
    """Lightweight phonetic transliteration for fallback cross-script fuzzy matching."""
    norm = normalize_text(text)
    return "".join(_HE_TO_LATIN.get(ch, ch) for ch in norm)


def has_hebrew(text: str) -> bool:
    return bool(_HEBREW_CHAR_RE.search(text))


def has_latin(text: str) -> bool:
    return bool(_LATIN_CHAR_RE.search(text))
