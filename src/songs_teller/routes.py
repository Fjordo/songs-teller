"""
Flask route handlers for Song Teller API.
"""

import json
import logging
import os
import shutil
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from flask import Flask, jsonify, request

from songs_teller import __version__
from songs_teller.config import config
from songs_teller.history import history
from songs_teller.llm import (
    DEFAULT_LOCAL_MODEL,
    DEFAULT_MODE,
    force_unload_model,
    process_with_llm,
)
from songs_teller.tts import play_and_delete, play_audio
from songs_teller.utils import get_project_root

logger = logging.getLogger(__name__)

MAX_FIELD_LENGTH = 200  # max characters for artist / title fields

DEFAULT_LOCAL_API_URL = "http://localhost:11434"

# Answered without a key: a client that cannot reach the server and one holding
# the wrong key are different problems, and telling them apart matters most
# exactly when the key is what is broken.
UNAUTHENTICATED_PATHS = frozenset({"/api/health"})

# In-memory storage for current song session
current_session: Dict[str, Any] = {
    "songs": [],
    "started_at": None,
    "last_updated": None,
}

# Protects all reads and writes to current_session across threads
_session_lock = threading.Lock()

# Reference to the most recent LLM thread — used by tests to join before asserting
_last_llm_thread: Optional[threading.Thread] = None


def _clear_session_locked() -> None:
    """Empty the current set. The caller must already hold ``_session_lock``."""
    current_session["songs"] = []
    current_session["started_at"] = None
    current_session["last_updated"] = None


def register_routes(app: Flask) -> None:
    """
    Register all API routes on the Flask app.

    Args:
        app: Flask application instance
    """

    @app.before_request
    def _check_api_key():
        """Reject requests that don't carry a valid X-Api-Key header.

        Authentication is only enforced when the API_KEY environment variable
        is set. When it is absent the server operates in open/dev mode.
        """
        if request.path in UNAUTHENTICATED_PATHS:
            return
        expected = os.environ.get("API_KEY")
        if not expected:
            return  # dev mode — no auth required
        provided = request.headers.get("X-Api-Key")
        if not provided or provided != expected:
            return jsonify({"error": "Unauthorized"}), 401

    @app.route("/api/health", methods=["GET"])
    def health():
        """Liveness probe. Cheap on purpose: it touches neither the LLM nor disk."""
        return jsonify({"status": "ok", "version": __version__}), 200

    @app.route("/api/session/songs", methods=["POST"])
    def add_song():
        """
        Add a song to the current set.

        Expected JSON body:
        {
            "artist": "Artist Name",
            "title": "Song Title"
        }
        """
        try:
            data = request.get_json(force=True, silent=True)

            if data is None:
                return jsonify({"error": "Invalid or missing JSON data provided"}), 400

            artist = data.get("artist")
            title = data.get("title")

            if not artist or not title:
                return jsonify({"error": "Both artist and title are required"}), 400

            if len(artist) > MAX_FIELD_LENGTH or len(title) > MAX_FIELD_LENGTH:
                return jsonify(
                    {"error": f"artist and title must not exceed {MAX_FIELD_LENGTH} characters"}
                ), 400

            song = {
                "artist": artist,
                "title": title,
                "timestamp": datetime.now().isoformat(),
            }

            with _session_lock:
                is_duplicate = any(
                    s["artist"] == artist and s["title"] == title
                    for s in current_session["songs"]
                )
                if not is_duplicate:
                    current_session["songs"].append(song)
                    current_session["last_updated"] = datetime.now().isoformat()
                    if current_session["started_at"] is None:
                        current_session["started_at"] = datetime.now().isoformat()
                total = len(current_session["songs"])

            if not is_duplicate:
                logger.info("Added: %s - %s (Total: %d)", artist, title, total)
                return jsonify(
                    {
                        "status": "success",
                        "message": "Song added",
                        "total_songs": total,
                    }
                ), 200
            else:
                logger.info("Skipped duplicate: %s - %s", artist, title)
                return jsonify(
                    {
                        "status": "skipped",
                        "message": "Song already in session",
                        "total_songs": total,
                    }
                ), 200

        except Exception as e:
            logger.error("Error in add_song: %s", e)
            return jsonify({"error": "Internal server error"}), 500

    @app.route("/api/session", methods=["GET"])
    def get_session():
        """Return the set being built right now."""
        with _session_lock:
            snapshot = {
                "song_count": len(current_session["songs"]),
                "started_at": current_session["started_at"],
                "last_updated": current_session["last_updated"],
                "songs": current_session["songs"].copy(),
            }
        return jsonify(snapshot), 200

    @app.route("/api/session/comment", methods=["POST"])
    def comment_session():
        """
        Close the current set and have it commented.

        The songs are snapshotted and the set emptied under one lock, so a
        track arriving mid-call joins the next set instead of vanishing. The
        response returns before the LLM and TTS have done anything: the
        commentary is produced on a background thread.

        Optional JSON body:
        {
            "play_opening_audio": false
        }
        """
        global _last_llm_thread
        try:
            data = request.get_json(silent=True) or {}
            play_opening_audio = data.get("play_opening_audio", False)

            with _session_lock:
                songs_snapshot = current_session["songs"].copy()
                _clear_session_locked()

            song_count = len(songs_snapshot)

            if song_count == 0:
                logger.info("Nothing to comment: the set was empty")
                return jsonify(
                    {
                        "status": "success",
                        "message": "Nothing to comment",
                        "songs_commented": 0,
                    }
                ), 200

            logger.info("Closing set with %d songs", song_count)

            if config.get("save_session", False):
                _save_session_to_file(songs_snapshot)

            _handle_buffered_audio()

            if play_opening_audio:
                threading.Thread(target=_play_opening_audio, daemon=True).start()

            _last_llm_thread = threading.Thread(
                target=process_with_llm, args=(songs_snapshot,), daemon=True
            )
            _last_llm_thread.start()

            return jsonify(
                {
                    "status": "success",
                    "message": "Set closed, commentary in progress",
                    "songs_commented": song_count,
                }
            ), 200

        except Exception as e:
            logger.error("Error in comment_session: %s", e)
            return jsonify({"error": "Internal server error"}), 500

    @app.route("/api/session", methods=["DELETE"])
    def discard_session():
        """
        Throw the current set away without commenting it.

        This is what ``POST /api/session/reset`` used to do with
        ``process: false`` — a different operation all along, not a mode of
        closing the set.
        """
        try:
            with _session_lock:
                song_count = len(current_session["songs"])
                _clear_session_locked()

            logger.info("Set discarded (%d songs)", song_count)
            return jsonify(
                {
                    "status": "success",
                    "message": "Set discarded",
                    "songs_discarded": song_count,
                }
            ), 200

        except Exception as e:
            logger.error("Error in discard_session: %s", e)
            return jsonify({"error": "Internal server error"}), 500

    @app.route("/api/history", methods=["DELETE"])
    def forget_history():
        """
        Forget the earlier sets of the night, on disk as well.

        This is the context the LLM actually carries: the rolling window that
        reaches the prompt as ``{recent_context}``. Unloading a model never
        cleared it, because the model never held it.
        """
        try:
            history.clear()
            logger.info("Session history cleared")
            return jsonify({"status": "success", "message": "History cleared"}), 200

        except Exception as e:
            logger.error("Error clearing history: %s", e)
            return jsonify({"status": "error", "message": "Internal server error"}), 500

    @app.route("/api/llm/unload", methods=["POST"])
    def unload_llm():
        """
        Free the local model from VRAM.

        Only ``local`` mode has a model to unload — in ``google`` mode the LLM
        is somebody else's server. That case answers 409 instead of reaching
        for localhost and reporting the connection refused as a server error.
        """
        mode = config.get("mode", DEFAULT_MODE)
        if mode != "local":
            return jsonify(
                {
                    "status": "error",
                    "message": f"No local model to unload in '{mode}' mode",
                }
            ), 409

        try:
            local_config = config.get("local", {})
            base_url = local_config.get("llm_api_url", DEFAULT_LOCAL_API_URL)
            model = local_config.get("llm_model", DEFAULT_LOCAL_MODEL)

            if force_unload_model(base_url, model):
                logger.info("Local model unloaded")
                return jsonify({"status": "success", "message": "Model unloaded"}), 200

            return jsonify({"status": "error", "message": "Failed to unload model"}), 502

        except Exception as e:
            logger.error("Error unloading model: %s", e)
            return jsonify({"status": "error", "message": "Internal server error"}), 500


def _handle_buffered_audio() -> None:
    """Play the previously buffered commentary audio if one exists."""
    if not config.get("buffer_audio", False) or not config.get("play_audio", False):
        return

    mode_config = config.get(config.get("mode", "google"), {})
    tts_opts = mode_config.get("tts_options", {})
    ext = tts_opts.get("response_format", "wav")

    base_path = get_project_root()
    buffer_file = base_path / f"buffered_commentary.{ext}"

    if not buffer_file.exists():
        logger.info("No buffered audio found. Nothing to play yet.")
        return

    playing_file = base_path / f"playing_commentary.{ext}"
    if playing_file.exists():
        try:
            playing_file.unlink()
        except Exception as e:
            logger.warning("Could not remove existing playing file: %s", e)

    shutil.move(str(buffer_file), str(playing_file))
    logger.info("Starting async playback of: %s", playing_file)
    threading.Thread(target=play_and_delete, args=(str(playing_file),), daemon=True).start()


_SESSIONS_DIR = get_project_root() / "data" / "sessions"


def _save_session_to_file(songs: List[Dict]) -> None:
    """Save songs to a timestamped JSON file inside data/sessions/."""
    try:
        _SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = _SESSIONS_DIR / f"song_session_{timestamp}.json"

        with open(filename, "w", encoding="utf-8") as f:
            json.dump(songs, f, indent=2, ensure_ascii=False)

        logger.info("Session saved to: %s", filename)
    except Exception as e:
        logger.warning("Error saving session to file: %s", e)


def _play_opening_audio() -> None:
    """Play the opening audio file. Path is resolved relative to the project root."""
    try:
        if not config.get("play_audio", False):
            return

        opening_audio_path = config.get("opening_audio_path")
        if not opening_audio_path:
            logger.info("No opening_audio_path configured. Skipping opening audio.")
            return

        audio_file = (get_project_root() / opening_audio_path).resolve()

        if not audio_file.exists():
            logger.warning("Opening audio file not found: %s", audio_file)
            return

        logger.info("Playing opening audio from: %s", audio_file)
        play_audio(str(audio_file))

    except Exception as e:
        logger.warning("Error playing opening audio: %s", e)
