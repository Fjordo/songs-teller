"""
Language profiles.

``language`` in config.json is the single switch that decides which prompt the
LLM is given, which voice reads the answer back and which text rules apply.
Every language-dependent mapping lives here, so no other module has to know
that Italian means "prompt.it.txt" and an it-IT voice.
"""

import logging
from typing import Dict, Optional, Tuple

from songs_teller.config import config

logger = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "it"

# Chirp 3 HD is Google's most natural voice family and covers both locales.
# Charon is a low male voice, which is what a DJ hand-off wants.
LANGUAGE_PROFILES = {
    "it": {
        "prompt_file": "prompt.it.txt",
        "google_voice": "it-IT-Chirp3-HD-Charon",
        "google_language_code": "it-IT",
    },
    "en": {
        "prompt_file": "prompt.txt",
        "google_voice": "en-US-Chirp3-HD-Charon",
        "google_language_code": "en-US",
    },
}

# Last resort when a config predates language profiles and sets nothing at all.
FALLBACK_VOICE = "en-US-Neural2-D"
FALLBACK_LANGUAGE_CODE = "en-US"

# Headings for the memory block the prompt carries. They are part of the
# prompt, so they have to be written in the language the model answers in.
CONTEXT_LABELS = {
    "it": {
        "header": "CONTESTO — cosa è già successo stasera:",
        "played": "Brani già suonati nei set precedenti:",
        "said": "Ultimo intervento andato in onda, solo per continuità:",
        "artists": "Artisti già passati stasera:",
        "topics": "Argomenti già trattati, da evitare:",
        "minute_ago": "un minuto fa",
        "minutes_ago": "{minutes} minuti fa",
    },
    "en": {
        "header": "CONTEXT — what has already happened tonight:",
        "played": "Songs played in earlier sets:",
        "said": "Last broadcast script, for continuity:",
        "artists": "Artists already played tonight:",
        "topics": "Topics already covered, to avoid:",
        "minute_ago": "a minute ago",
        "minutes_ago": "{minutes} minutes ago",
    },
}


def get_language() -> str:
    """
    Return the configured language, falling back to the default when unknown.

    Returns:
        A language key present in LANGUAGE_PROFILES
    """
    language = config.get("language", DEFAULT_LANGUAGE)
    if language not in LANGUAGE_PROFILES:
        logger.warning(
            "Unknown language %r — using %r. Supported: %s.",
            language,
            DEFAULT_LANGUAGE,
            ", ".join(LANGUAGE_PROFILES),
        )
        language = DEFAULT_LANGUAGE
    return language


def get_profile(language: Optional[str] = None) -> Dict[str, str]:
    """Return the profile for the given (or configured) language."""
    return LANGUAGE_PROFILES[language if language in LANGUAGE_PROFILES else get_language()]


def get_prompt_file(language: Optional[str] = None) -> str:
    """
    Return the prompt file to load.

    An explicit ``prompt_file`` in config.json wins — that is the hook for a
    custom persona — but leaving it unset lets the prompt follow the language.

    Returns:
        A file name relative to the config directory
    """
    return config.get("prompt_file") or get_profile(language)["prompt_file"]


def get_context_labels(language: Optional[str] = None) -> Dict[str, str]:
    """
    Return the memory-block headings for the given (or configured) language.

    Returns:
        A dict with 'header', 'played', 'said', 'minute_ago' and 'minutes_ago'
        keys
    """
    language = language if language in CONTEXT_LABELS else get_language()
    return CONTEXT_LABELS.get(language, CONTEXT_LABELS[DEFAULT_LANGUAGE])


def resolve_google_voice(
    google_config: Dict, language: Optional[str] = None
) -> Tuple[str, str]:
    """
    Resolve the Google TTS voice and language code for the active language.

    Precedence: a per-language entry under ``google.voices``, then the built-in
    profile for that language, then the flat ``tts_voice`` /
    ``tts_language_code`` keys that older configs used.

    Args:
        google_config: The "google" section of the configuration
        language: Language key, or None to use the configured one

    Returns:
        Tuple of (voice name, BCP-47 language code)
    """
    language = language if language in LANGUAGE_PROFILES else get_language()
    profile = get_profile(language)
    entry = (google_config.get("voices") or {}).get(language, {})

    voice = (
        entry.get("tts_voice")
        or profile.get("google_voice")
        or google_config.get("tts_voice")
        or FALLBACK_VOICE
    )
    language_code = (
        entry.get("tts_language_code")
        or profile.get("google_language_code")
        or google_config.get("tts_language_code")
        or FALLBACK_LANGUAGE_CODE
    )
    return voice, language_code
