"""
Narration shaping — what the speaker is asked to say, and for how long.

This is the layer between the raw session and the LLM call: it owns the prompt
template, the song list rendering and the length budget. ``llm.py`` stays a
thin provider dispatcher on top of it.
"""

import json
import logging
import re
from typing import Dict, List, Optional, Tuple

from songs_teller.config import config
from songs_teller.language import get_language, get_prompt_file
from songs_teller.music_facts import MusicFact
from songs_teller.text_prep import clean_track_field, trim_to_word_limit
from songs_teller.utils import get_config_path

logger = logging.getLogger(__name__)

DEFAULT_PROMPT_TEMPLATE = "Analyze these songs:\n{songs_list}"

# Where the memory of the earlier sets lands in the template. It collapses to
# nothing on the first session of the night.
CONTEXT_PLACEHOLDER = "{recent_context}"
FACTS_PLACEHOLDER = "{music_facts}"

# How long the narration should run. Word budgets assume a speaking rate of
# roughly 2.75 words per second: the HD voices deliver about 2.5 at
# speaking_rate 1.0, and config.json runs them at 1.10. Raising the rate buys
# words rather than time — the durations below are what the DJ planned the gap
# around, so they stay put and the budgets grow to fill them. Change the rate
# in config.json and these numbers need revisiting.
# The token caps bound generation time — the wait between sets is what the DJ
# actually feels — and already sit well above the word budgets, so they are
# unchanged.
NARRATION_LENGTHS = {
    "short": {"seconds": 15, "max_words": 40, "max_output_tokens": 300},
    "medium": {"seconds": 30, "max_words": 85, "max_output_tokens": 500},
    "long": {"seconds": 45, "max_words": 125, "max_output_tokens": 700},
    # Room for a monologue with a real arc rather than a recap. The token cap
    # leaves headroom above the word budget for the script's editorial fields.
    "extended": {"seconds": 100, "max_words": 275, "max_output_tokens": 1600},
}
DEFAULT_NARRATION_LENGTH = "medium"

# The word budget is a target, not a hard limit: only trim well past it, and
# always on a sentence boundary.
TRIM_TOLERANCE = 1.4


def resolve_narration_length() -> Dict[str, int]:
    """
    Resolve the configured narration length into its budget.

    Returns:
        A dict with 'seconds', 'max_words' and 'max_output_tokens'
    """
    name = config.get("narration_length", DEFAULT_NARRATION_LENGTH)
    if name not in NARRATION_LENGTHS:
        logger.warning(
            "Unknown narration_length %r — using %r. Valid values: %s.",
            name,
            DEFAULT_NARRATION_LENGTH,
            ", ".join(NARRATION_LENGTHS),
        )
        name = DEFAULT_NARRATION_LENGTH
    return NARRATION_LENGTHS[name]


def load_prompt_template(prompt_file: Optional[str] = None) -> str:
    """
    Load the prompt template for the active language.

    Args:
        prompt_file: File name relative to config/, or None to resolve it
            from the configured language

    Returns:
        The template text, or a minimal default when the file is unreadable
    """
    prompt_file = prompt_file or get_prompt_file()
    try:
        prompt_path = get_config_path(prompt_file)
        if prompt_path.exists():
            return prompt_path.read_text(encoding="utf-8")
        logger.warning("Prompt file not found at: %s", prompt_path)
    except Exception as e:
        logger.warning("Could not read prompt file: %s", e)
    return DEFAULT_PROMPT_TEMPLATE


def format_song_list(songs: List[Dict[str, str]]) -> str:
    """
    Format the song list for the prompt, stripping DJ-software tagging noise.

    "(Remastered 2011)" and friends would otherwise be quoted back in the
    commentary and then read out loud.
    """
    return "\n".join(
        "- {} - {}".format(
            clean_track_field(song["artist"]), clean_track_field(song["title"])
        )
        for song in songs
    )


def build_prompt(
    songs: List[Dict[str, str]],
    narration: Optional[Dict[str, int]] = None,
    prompt_file: Optional[str] = None,
    recent_context: str = "",
    facts: Optional[Dict[str, MusicFact]] = None,
) -> str:
    """
    Render the prompt for a session.

    Args:
        songs: The songs played in the session
        narration: Length budget, or None to resolve it from configuration
        prompt_file: Prompt override, or None to follow the language
        recent_context: The memory block from ``history``, or "" for the first
            session of the night

    Returns:
        The prompt to send to the LLM
    """
    narration = narration or resolve_narration_length()
    prompt = load_prompt_template(prompt_file)

    if recent_context and CONTEXT_PLACEHOLDER not in prompt:
        # A custom prompt that predates session memory would silently drop it.
        logger.warning(
            "Prompt template has no %s placeholder — the speaker will not hear "
            "about the previous sets.",
            CONTEXT_PLACEHOLDER,
        )

    values = {
        CONTEXT_PLACEHOLDER: recent_context,
        FACTS_PLACEHOLDER: _format_facts(facts or {}),
        "{songs_list}": format_song_list(songs),
        "{target_seconds}": str(narration["seconds"]),
        "{max_words}": str(narration["max_words"]),
    }
    return re.sub(
        "|".join(re.escape(placeholder) for placeholder in values),
        lambda match: values[match.group()],
        prompt,
    )


def _format_facts(facts: Dict[str, MusicFact]) -> str:
    italian = get_language() == "it"
    if not facts:
        return "Nessun fatto verificato per questo set." if italian else "No verified facts for this set."
    labels = {
        "note": "Nota editoriale" if italian else "Editorial note",
        "work": "Contesto dell'opera o brano" if italian else "Work or song context",
        "artist": "Contesto dell'artista" if italian else "Artist context",
        "recording_date": "Dato di catalogo della registrazione" if italian else "Recording catalog entry",
    }
    return "\n".join(
        f"- {label} | {fact.track} | {labels[fact.kind] + ': ' if fact.kind in labels else ''}"
        f"{fact.text} | {fact.source}"
        for label, fact in facts.items()
    )


def parse_script(content: str, facts: Dict[str, MusicFact]) -> Tuple[str, str, List[str]]:
    """Read the editorial fields without sending them to TTS. Accept old plain-text prompts."""
    content = content.strip()
    candidate = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content, flags=re.IGNORECASE)
    if not candidate.startswith("{"):
        return content, "", []
    try:
        response = json.loads(candidate)
    except ValueError:
        logger.warning("The model returned an incomplete narration document")
        return "", "", []
    if not isinstance(response, dict) or not isinstance(response.get("script"), str):
        return "", "", []
    topic = response.get("topic", "")
    topic = " ".join(topic.split())[:120] if isinstance(topic, str) else ""
    labels = response.get("used_fact_ids", [])
    if not isinstance(labels, list):
        labels = []
    fact_ids = dict.fromkeys(
        facts[label].id for label in labels if isinstance(label, str) and label in facts
    )
    return response["script"].strip(), topic, list(fact_ids)


def enforce_length(content: str, narration: Optional[Dict[str, int]] = None) -> str:
    """
    Trim the model's answer back to the length budget when it overshoots.

    Args:
        content: The generated commentary
        narration: Length budget, or None to resolve it from configuration

    Returns:
        The commentary, trimmed on a sentence boundary if it ran long
    """
    narration = narration or resolve_narration_length()
    hard_limit = int(narration["max_words"] * TRIM_TOLERANCE)
    content = content.strip()
    if len(content.split()) <= hard_limit:
        return content
    return trim_to_word_limit(content, hard_limit)
