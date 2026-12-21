#!/usr/bin/env python3
"""
Song Teller API Server — Main Flask application.
"""

import argparse
import logging
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from flask import Flask

from songs_teller.config import config, load_config, loaded_dotenv
from songs_teller.history import is_enabled, is_persisted, memory_windows, set_enabled
from songs_teller.language import get_language, resolve_google_voice
from songs_teller.llm import DEFAULT_GOOGLE_MODEL, DEFAULT_LOCAL_MODEL, DEFAULT_MODE
from songs_teller.narration import resolve_narration_length
from songs_teller.routes import register_routes

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger(__name__)

#: Readable labels for the settings the banner spells out one per line. A key
#: missing from here is still printed, under its own name: adding one to
#: config.json must never drop it from the banner by forgetfulness.
_FIELD_LABELS = {
    "search_grounding": "Grounding",
    "musicbrainz": "MusicBrainz",
    "thinking_level": "Thinking",
    "tts_key_path": "TTS key",
    "llm_api_url": "LLM URL",
    "tts_api_url": "TTS URL",
    "tts_options": "TTS options",
    "save_session": "Save session",
    "opening_audio_path": "Opening audio",
    "normalize_peak_dbfs": "Peak",
    "prompt_file": "Prompt file",
}

#: Settings the banner already reports above, in its own words.
_SHOWN_IN_MODE_SECTION = ("llm_model", "voices", "tts_voice", "tts_language_code")
_SHOWN_AT_TOP_LEVEL = (
    "mode", "language", "narration_length",
    "play_audio", "buffer_audio", "memory", "google", "local",
)


def _make_output_encoding_safe() -> None:
    """Never let the console's encoding be what stops the server.

    The banner opens with an emoji and the commentary carries whatever the
    model wrote; a Windows console still defaults to cp1252, where either one
    raises UnicodeEncodeError before the first line is out. The launchers set
    PYTHONIOENCODING for us, but the API is also started by hand, and dying on
    the title line is a poor way to find that out. Replacing the odd
    unprintable character costs a mangled glyph and saves the process.

    Done here rather than in ``create_app``: it is a decision about this
    process's console, and a host that embeds the app keeps its own streams.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, OSError, ValueError):
            # A stream that cannot be reconfigured — a pipe a test put there,
            # something that is not a text wrapper — is left as it is.
            pass


def _format_setting(value: Any) -> str:
    """Render one setting for the banner, nested blocks included."""
    if isinstance(value, bool):
        return "ON" if value else "OFF"
    if value is None:
        return "(not set)"
    if isinstance(value, dict):
        # Kept to one line: the banner has to stay readable, but a key added
        # inside a nested block still has to show itself.
        keys = list(value)
        inner = ", ".join(f"{k}={value[k]}" for k in keys[:3])
        if len(keys) > 3:
            inner += f", ... (+{len(keys) - 3})"
        return "{" + inner + "}"
    return str(value)


def _setting_rows(
    values: Dict[str, Any], already_shown: Sequence[str]
) -> List[Tuple[str, str]]:
    """Every setting the banner has not already said in its own words.

    The keys come from the configuration itself rather than from a list kept
    here, so a setting added to config.json cannot quietly stay invisible.
    Today the one that matters is ``search_grounding``: it decides whether a
    call can succeed at all on the free tier, and it appeared nowhere.
    """
    return [
        (_FIELD_LABELS.get(key, key), _format_setting(values[key]))
        for key in values
        if key not in already_shown
    ]


def _credential_rows() -> List[Tuple[str, str]]:
    """Which key is in play, and which file it came from.

    Only the last four characters are shown: enough to tell two keys apart in a
    log or a screenshot, worthless to anyone else who reads it. A key that is
    not the one just written into the .env, or a source that is not the file
    that was edited, explains a 429 faster than any dashboard.
    """
    key = os.environ.get("GOOGLE_AI_STUDIO_API_KEY")
    return [
        ("Key", f"...{key[-4:]}" if key else "MISSING"),
        ("From", loaded_dotenv() or "(no .env: inherited environment only)"),
    ]


def _print_rows(rows: List[Tuple[str, str]]) -> None:
    """Print the rows in one column, whichever section they came from."""
    if not rows:
        return
    width = max(len(label) for label, _ in rows) + 1
    for label, value in rows:
        print(f"  {label + ':':<{width}} {value}")


def create_app() -> Flask:
    """
    Create and configure the Flask application.

    Returns:
        Configured Flask application instance
    """
    app = Flask(__name__)
    load_config()
    register_routes(app)
    return app


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """
    Parse the command line.

    Args:
        argv: Arguments to parse, or None to read them from the process

    Returns:
        The parsed namespace — ``memory`` is None when neither switch was given
    """
    parser = argparse.ArgumentParser(
        prog="songs-teller",
        description="Song Teller API server.",
    )
    memory = parser.add_mutually_exclusive_group()
    memory.add_argument(
        "--memory",
        dest="memory",
        action="store_true",
        default=None,
        help="Let the speaker remember the earlier sets of the night (default).",
    )
    memory.add_argument(
        "--no-memory",
        dest="memory",
        action="store_false",
        help="Comment every set on its own, with no memory of the previous ones.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    """Start the Songs Teller API server (console script entry point)."""
    _make_output_encoding_safe()
    args = parse_args(argv)
    app = create_app()

    # After create_app: load_config() would otherwise overwrite the override.
    if args.memory is not None:
        set_enabled(args.memory)

    mode = config.get("mode", DEFAULT_MODE)
    mode_config = config.get(mode, {})
    language = get_language()
    narration = resolve_narration_length()

    print("=" * 60)
    print("🎵 Song Teller API Server")
    print("=" * 60)
    print(f"\n  Mode:  {mode.upper()}")
    if mode == "google":
        voice, language_code = resolve_google_voice(mode_config, language)
        print(f"  LLM:   Google ({mode_config.get('llm_model', DEFAULT_GOOGLE_MODEL)})")
        print(f"  TTS:   Google Cloud TTS ({voice}, {language_code})")
    else:
        print(f"  LLM:   Ollama ({mode_config.get('llm_model', DEFAULT_LOCAL_MODEL)}) @ {mode_config.get('llm_api_url', 'http://localhost:11434')}")
        print(f"  TTS:   Chatterbox @ {mode_config.get('tts_api_url', 'N/A')}")
    print(f"  Lang:  {language} | Narration: {config.get('narration_length', 'medium')} (~{narration['seconds']}s)")
    print(f"  Audio: {'ON' if config.get('play_audio') else 'OFF'} | Buffer: {'ON' if config.get('buffer_audio') else 'OFF'}")
    if is_enabled():
        track_minutes, broadcast_minutes = memory_windows()
        persistence = "ON" if is_persisted() else "OFF"
        print(f"  Memory: ON | Tracks: {track_minutes} min | Broadcasts: {broadcast_minutes} min | Disk: {persistence}")
    else:
        print("  Memory: OFF")
    rows = _credential_rows() if mode == "google" else []
    rows += _setting_rows(mode_config, _SHOWN_IN_MODE_SECTION)
    rows += _setting_rows(config, _SHOWN_AT_TOP_LEVEL)
    _print_rows(rows)
    print(f"\nEndpoints:")
    print("  GET    /api/health           - Liveness (no API key required)")
    print("  POST   /api/session/songs    - Add a song to the current set")
    print("  GET    /api/session          - Current set status")
    print("  POST   /api/session/comment  - Close the set and comment it")
    print("  DELETE /api/session          - Discard the set without commenting")
    print("  DELETE /api/history          - Forget the earlier sets of the night")
    if mode == "local":
        print(f"  POST   /api/llm/unload       - Free {mode_config.get('llm_model', DEFAULT_LOCAL_MODEL)} from VRAM")
    else:
        print(f"  POST   /api/llm/unload       - Local mode only (409 in {mode} mode)")
    print(f"\nServer starting on http://localhost:5000")
    print("=" * 60 + "\n")

    app.run(host="0.0.0.0", port=5000, debug=False)


if __name__ == "__main__":
    main()
