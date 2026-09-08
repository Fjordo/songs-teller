"""
Text preparation for LLM input and TTS output.

Two concerns live here:

* cleaning the raw track metadata coming from the DJ software before it
  reaches the LLM (``clean_track_field``);
* turning the LLM's written answer into something a speech engine can read
  out loud without stumbling — markdown stripping, abbreviation expansion,
  length trimming and the pronunciation lexicon.
"""

import json
import logging
import re
from typing import Dict, List, Optional, Tuple

from songs_teller.language import DEFAULT_LANGUAGE
from songs_teller.utils import get_config_path

logger = logging.getLogger(__name__)

PRONUNCIATION_FILE = "pronunciations.json"

# ---------------------------------------------------------------------------
# Track metadata cleanup
# ---------------------------------------------------------------------------

# Phrases that mark a parenthetical or a trailing segment as tagging noise from
# the DJ software rather than part of the real title. Matched as substrings, so
# "(Remastered 2011)" and "(2009 Digital Remaster)" both go.
_NOISE_PHRASES = (
    "remaster",
    "official video",
    "official audio",
    "official music video",
    "official lyric",
    "lyric video",
    "lyrics",
    "radio edit",
    "album version",
    "single version",
    "extended version",
    "extended mix",
    "original mix",
    "club mix",
    "bonus track",
    "anniversary edition",
    "deluxe edition",
    "special edition",
    "clean version",
    "mono version",
    "stereo version",
    "free download",
    "full album",
    "video ufficiale",
    "audio ufficiale",
)

# A parenthetical made up entirely of these tokens (or of bare numbers) is noise
# as well. Keeping the check token-based leaves "(Reprise)" and the "(Don't
# Fear)" of "(Don't Fear) The Reaper" untouched while dropping "(HD)".
_NOISE_TOKENS = frozenset(
    {
        "hd",
        "hq",
        "4k",
        "1080p",
        "720p",
        "explicit",
        "audio",
        "video",
        "visualizer",
        "official",
        "remastered",
        "remaster",
    }
)

_BRACKET_RE = re.compile(r"[\(\[]([^\(\)\[\]]*)[\)\]]")
_TRAILING_TAG_RE = re.compile(r"\s*[-–—|]\s*([^-–—|]+)$")


def _is_noise(content: str) -> bool:
    """True when a bracketed or trailing segment is metadata rather than title."""
    lowered = content.strip().lower()
    if not lowered:
        return True
    if any(phrase in lowered for phrase in _NOISE_PHRASES):
        return True
    tokens = re.findall(r"[a-z0-9']+", lowered)
    return bool(tokens) and all(t in _NOISE_TOKENS or t.isdigit() for t in tokens)


def clean_track_field(value: str) -> str:
    """
    Strip tagging noise from an artist or title coming from the DJ software.

    "Karma Police (Remastered 2011) - Official Video" becomes "Karma Police",
    while meaningful parentheticals such as "(Reprise)" survive.

    Args:
        value: Raw artist or title string

    Returns:
        The cleaned string
    """
    if not value:
        return value

    cleaned = _BRACKET_RE.sub(
        lambda m: "" if _is_noise(m.group(1)) else m.group(0), value
    )

    # Trailing tags can stack: "... - Live - Remastered 2011".
    for _ in range(3):
        match = _TRAILING_TAG_RE.search(cleaned)
        if not match or not _is_noise(match.group(1)):
            break
        cleaned = cleaned[: match.start()]

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned.strip(" -–—|").strip()


# ---------------------------------------------------------------------------
# TTS text sanitization
# ---------------------------------------------------------------------------

# Block-level rules, applied before the list and emphasis passes. The
# horizontal-rule rule has to run before list stripping, or "- - -" would look
# like a bullet item.
_BLOCK_RULES = (
    (re.compile(r"```.*?```", re.DOTALL), " "),
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"={2,}[^=]*?={2,}", re.DOTALL), " "),  # === LLM Analysis ===
    (re.compile(r"!?\[([^\]]*)\]\([^)]*\)"), r"\1"),  # links and images
    (re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE), ""),  # headings
    (re.compile(r"^\s*>\s?", re.MULTILINE), ""),  # blockquotes
    (re.compile(r"^\s*(?:[-*_]\s*){3,}$", re.MULTILINE), ""),  # horizontal rules
)

_INLINE_RULES = (
    (re.compile(r"\*\*(.+?)\*\*", re.DOTALL), r"\1"),
    (re.compile(r"__(.+?)__", re.DOTALL), r"\1"),
    (re.compile(r"\*(.+?)\*", re.DOTALL), r"\1"),
    (re.compile(r"(?<!\w)_(.+?)_(?!\w)", re.DOTALL), r"\1"),
)

_LIST_ITEM_RE = re.compile(r"^[ \t]*(?:[-*•+]|\d+[.)])[ \t]+(.*)$", re.MULTILINE)
# The ellipsis is here in its typographic form too: list markers are stripped
# before punctuation is normalized, and "…" already closes the phrase.
_TERMINAL_PUNCTUATION = ".!?:;,…"


def _strip_list_markers(text: str) -> str:
    """
    Drop bullet and numbering markers, closing each item with a full stop.

    Without the added punctuation the items run into one another as a single
    breathless sentence once the line breaks are gone.
    """

    def unmark(match):
        item = match.group(1).rstrip()
        if item and item[-1] not in _TERMINAL_PUNCTUATION:
            item += "."
        return item

    return _LIST_ITEM_RE.sub(unmark, text)

# Emoji and pictographs: an LLM sprinkles them freely and engines either read
# their name out loud or choke on them.
_EMOJI_RE = re.compile(
    "["
    "\U0001f000-\U0001faff"
    "\U00002600-\U000027bf"
    "\U00002190-\U000021ff"
    "\U0000fe00-\U0000fe0f"
    "\U00002b00-\U00002bff"
    "]+"
)

_CHAR_REPLACEMENTS = {
    "“": '"',
    "”": '"',
    "„": '"',
    "«": '"',
    "»": '"',
    "‘": "'",
    "’": "'",
    "′": "'",
    "…": "...",
    " ": " ",
    "−": "-",
    # An em/en dash is a pause, not a word: a comma is what the engine reads.
    "–": ", ",
    "—": ", ",
}

_ABBREVIATIONS = {
    "it": (
        (r"\bfeat\b\.?", "featuring"),
        (r"\bft\b\.?", "featuring"),
        (r"\bvs\b\.?", "contro"),
        (r"\becc\b\.?", "eccetera"),
        (r"\bad\s+es\b\.?", "ad esempio"),
        (r"\bvol\b\.", "volume"),
        (r"\bpt\b\.", "parte"),
        (r"\bca\b\.", "circa"),
        (r"&", " e "),
        (r"(\d)\s*%", r"\1 per cento"),
    ),
    "en": (
        (r"\bfeat\b\.?", "featuring"),
        (r"\bft\b\.?", "featuring"),
        (r"\bvs\b\.?", "versus"),
        (r"\betc\b\.?", "et cetera"),
        (r"\be\.g\.", "for example"),
        (r"\bi\.e\.", "that is"),
        (r"\bvol\b\.", "volume"),
        (r"\bpt\b\.", "part"),
        (r"&", " and "),
        (r"(\d)\s*%", r"\1 percent"),
    ),
}

_COMPILED_ABBREVIATIONS = {
    lang: tuple((re.compile(pattern, re.IGNORECASE), repl) for pattern, repl in rules)
    for lang, rules in _ABBREVIATIONS.items()
}


def _normalize_whitespace(text: str) -> str:
    """Collapse runs of spaces while keeping paragraph breaks intact."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def sanitize_for_tts(text: str, language: str = DEFAULT_LANGUAGE) -> str:
    """
    Turn LLM prose into text a speech engine reads cleanly.

    Strips markdown and emoji, normalizes typographic punctuation and expands
    the abbreviations that would otherwise be spelled out letter by letter.
    Paragraph breaks are preserved — they carry the phrasing.

    Args:
        text: Raw text from the LLM
        language: Language code ("it" or "en") selecting the abbreviation rules

    Returns:
        Sanitized text
    """
    if not text:
        return ""

    for pattern, replacement in _BLOCK_RULES:
        text = pattern.sub(replacement, text)

    text = _strip_list_markers(text)

    for pattern, replacement in _INLINE_RULES:
        text = pattern.sub(replacement, text)

    text = _EMOJI_RE.sub(" ", text)

    for source, target in _CHAR_REPLACEMENTS.items():
        text = text.replace(source, target)

    rules = _COMPILED_ABBREVIATIONS.get(language, _COMPILED_ABBREVIATIONS["it"])
    for pattern, replacement in rules:
        text = pattern.sub(replacement, text)

    # Dash-to-comma can leave doubled or orphaned punctuation behind.
    text = re.sub(r",\s*(?=[,.;:!?])", "", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\.{4,}", "...", text)

    return _normalize_whitespace(text)


def flatten_paragraphs(text: str) -> str:
    """Collapse text onto a single line — what the local Chatterbox API expects."""
    return re.sub(r"\s+", " ", text.replace('"', "'")).strip()


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def trim_to_word_limit(text: str, max_words: int) -> str:
    """
    Drop whole sentences from the end until the text fits ``max_words``.

    A safety net for when the LLM ignores the requested length: cutting on a
    sentence boundary keeps the narration from ending mid-phrase. The first
    sentence is always kept, however long it is.

    Args:
        text: Text to trim
        max_words: Maximum number of words to keep (<= 0 disables trimming)

    Returns:
        The trimmed text
    """
    if max_words <= 0 or not text:
        return text

    words_so_far = 0
    kept = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        sentence_words = len(sentence.split())
        if kept and words_so_far + sentence_words > max_words:
            break
        kept.append(sentence)
        words_so_far += sentence_words

    trimmed = " ".join(kept).strip()
    if len(trimmed.split()) < len(text.split()):
        logger.info(
            "Narration trimmed from %d to %d words (limit %d).",
            len(text.split()),
            len(trimmed.split()),
            max_words,
        )
    return trimmed


# ---------------------------------------------------------------------------
# Pronunciation lexicon
# ---------------------------------------------------------------------------

_lexicon_cache = None  # type: Optional[Dict]

VALID_LEXICON_MODES = ("respell", "ipa", "off")


def load_lexicon(force_reload: bool = False) -> Dict:
    """
    Load config/pronunciations.json.

    Returns a dict with a ``mode`` key ("respell", "ipa" or "off"), the
    ``language`` the respellings are written for and an ``entries`` mapping of
    phrase to {"respell": str, "ipa": str}. A missing or malformed file yields
    an empty, disabled lexicon rather than an error.
    """
    global _lexicon_cache
    if _lexicon_cache is not None and not force_reload:
        return _lexicon_cache

    lexicon = {"mode": "off", "language": None, "entries": {}}
    try:
        path = get_config_path(PRONUNCIATION_FILE)
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            mode = raw.get("mode", "respell")
            if mode not in VALID_LEXICON_MODES:
                logger.warning(
                    "Unknown pronunciation mode %r, falling back to 'respell'.", mode
                )
                mode = "respell"
            entries = {
                phrase: entry
                for phrase, entry in (raw.get("entries") or {}).items()
                if not phrase.startswith("_") and isinstance(entry, dict)
            }
            lexicon = {
                "mode": mode,
                "language": raw.get("language"),
                "entries": entries,
            }
            logger.info(
                "Pronunciation lexicon loaded: %d entries, mode=%s, language=%s",
                len(entries),
                mode,
                lexicon["language"],
            )
    except Exception as e:
        logger.warning("Could not read pronunciation lexicon: %s", e)

    _lexicon_cache = lexicon
    return lexicon


def _phrase_pattern(phrase: str):
    return re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", re.IGNORECASE)


def apply_respellings(
    text: str, lexicon: Optional[Dict] = None, language: Optional[str] = None
) -> str:
    """
    Replace known phrases with a phonetic respelling in the target language.

    Unlike the IPA route this works with every voice and locale, because the
    engine only ever sees ordinary text. A respelling is written for one
    language's orthography, so a lexicon declaring a ``language`` is skipped
    when a different one is active.
    """
    lexicon = load_lexicon() if lexicon is None else lexicon
    if lexicon.get("mode") != "respell":
        return text

    lexicon_language = lexicon.get("language")
    if language and lexicon_language and lexicon_language != language:
        logger.info(
            "Skipping respellings: lexicon is for %r, active language is %r.",
            lexicon_language,
            language,
        )
        return text

    # Longest phrases first, so "Depeche Mode" wins over a "Mode" entry.
    for phrase in sorted(lexicon["entries"], key=len, reverse=True):
        respelling = lexicon["entries"][phrase].get("respell")
        if respelling:
            text = _phrase_pattern(phrase).sub(respelling, text)
    return text


def ipa_entries_for(text: str, lexicon: Optional[Dict] = None) -> List[Tuple[str, str]]:
    """
    Collect the (phrase, IPA) pairs whose phrase actually occurs in the text.

    Google's custom pronunciations need an exact match of the phrase in the
    input, so sending entries that are not present only bloats the request.
    """
    lexicon = load_lexicon() if lexicon is None else lexicon
    if lexicon.get("mode") != "ipa":
        return []

    matches = []
    for phrase, entry in lexicon["entries"].items():
        ipa = entry.get("ipa")
        if ipa and _phrase_pattern(phrase).search(text):
            matches.append((phrase, ipa))
    return matches
