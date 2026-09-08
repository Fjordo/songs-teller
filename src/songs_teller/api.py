#!/usr/bin/env python3
"""
Song Teller API Server — Main Flask application.
"""

import logging

from flask import Flask

from songs_teller.config import config, load_config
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


def main() -> None:
    """Start the Songs Teller API server (console script entry point)."""
    app = create_app()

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
    print(f"\nEndpoints:")
    print("  POST /api/song              - Add a song to current session")
    print("  POST /api/session/reset     - Reset session (process songs)")
    print("  GET  /api/session/status    - Get current session status")
    print("  POST /api/llm/context/reset - Unload Ollama model (local mode)")
    print(f"\nServer starting on http://localhost:5000")
    print("=" * 60 + "\n")

    app.run(host="0.0.0.0", port=5000, debug=False)


if __name__ == "__main__":
    main()
