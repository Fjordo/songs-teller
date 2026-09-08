"""
Memory of the night — what was already played, and what was already said.

Each session reset used to reach the LLM on its own: the speaker knew the songs
in front of it and nothing else, so it could not tie a set back to the one
before it and had no way of noticing it was telling the same anecdote twice.
This module keeps a rolling window of the recent sessions — their songs and the
commentary that was actually spoken — and renders it into the block the prompt
carries as ``{recent_context}``.

The window is short on purpose: a set from three hours ago is not something a
DJ would call back to, and stale material only crowds the prompt.
"""

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from songs_teller.config import config
from songs_teller.language import get_context_labels
from songs_teller.text_prep import clean_track_field
from songs_teller.utils import get_project_root

logger = logging.getLogger(__name__)

# How far back the speaker is allowed to remember, and how many sessions of it
# reach the prompt. Four sets is about as much as half an hour holds.
DEFAULT_WINDOW_MINUTES = 30
DEFAULT_MAX_SESSIONS = 4

HISTORY_FILE = "history.json"


def _memory_config() -> Dict:
    """Return the ``memory`` section of the configuration."""
    section = config.get("memory")
    return section if isinstance(section, dict) else {}


def is_enabled() -> bool:
    """True when the speaker is allowed to remember the earlier sets."""
    return bool(_memory_config().get("enabled", True))


def set_enabled(enabled: bool) -> None:
    """
    Turn session memory on or off, overriding config.json.

    This is what ``--memory`` / ``--no-memory`` reach: a night where the DJ
    wants every set commented on its own is a command-line decision, not an
    edit to the configuration file.
    """
    section = config.get("memory")
    if not isinstance(section, dict):
        section = {}
        config["memory"] = section
    section["enabled"] = enabled


class SessionHistory:
    """
    A rolling window of recent sessions, optionally persisted to disk.

    The window lives in memory because the server normally runs for a whole
    night in one process. It is also written to ``data/history.json`` so that
    restarting mid-evening — which happens — does not cost the speaker its
    memory of the last half hour.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path if path is not None else get_project_root() / "data" / HISTORY_FILE
        self._entries: List[Dict] = []
        self._loaded = False
        self._lock = threading.Lock()

    # -- recording ---------------------------------------------------------

    def remember(self, songs: List[Dict[str, str]], commentary: str = "") -> Dict:
        """
        Record a closed session.

        The songs are stored as the session closes rather than after the
        commentary comes back, so a failed LLM call still leaves a trace of
        what was played.

        Args:
            songs: The songs of the session
            commentary: The spoken text, when it is already known

        Returns:
            The stored entry — pass it to :meth:`attach_commentary` later
        """
        entry = {
            "at": datetime.now().isoformat(),
            "songs": [
                {"artist": song.get("artist", ""), "title": song.get("title", "")}
                for song in songs
            ],
            "commentary": commentary,
        }
        if not is_enabled():
            # Switched off means switched off: nothing is kept, on disk either.
            return entry

        with self._lock:
            self._load_locked()
            self._entries.append(entry)
            self._prune_locked()
            self._save_locked()
        return entry

    def attach_commentary(self, entry: Dict, commentary: str) -> None:
        """Fill in the spoken text of an entry returned by :meth:`remember`."""
        with self._lock:
            entry["commentary"] = commentary
            self._save_locked()

    def clear(self) -> None:
        """Forget everything, on disk as well."""
        with self._lock:
            self._entries = []
            self._loaded = True
            self._save_locked()

    # -- reading -----------------------------------------------------------

    def recent(
        self, now: Optional[datetime] = None, exclude: Optional[Dict] = None
    ) -> List[Dict]:
        """
        Return the entries still inside the window, oldest first.

        Args:
            now: Reference instant, for tests
            exclude: An entry to leave out — normally the session being
                narrated right now, which is in the window but is not history

        Returns:
            At most ``max_sessions`` entries, newest last
        """
        now = now or datetime.now()
        window = timedelta(minutes=_memory_config().get("window_minutes", DEFAULT_WINDOW_MINUTES))
        max_sessions = _memory_config().get("max_sessions", DEFAULT_MAX_SESSIONS)

        with self._lock:
            self._load_locked()
            entries = list(self._entries)

        fresh = [
            e for e in entries if _within(e, now, window) and e is not exclude
        ]
        return fresh[-max_sessions:] if max_sessions else fresh

    def format_context(
        self, now: Optional[datetime] = None, exclude: Optional[Dict] = None
    ) -> str:
        """
        Render the recent window as the prompt's context block.

        Returns:
            The block to substitute for ``{recent_context}``, or "" when the
            memory is empty or disabled
        """
        if not is_enabled():
            return ""

        now = now or datetime.now()
        entries = self.recent(now, exclude=exclude)
        if not entries:
            return ""

        labels = get_context_labels()
        lines = [labels["header"], labels["played"]]

        for entry in entries:
            elapsed = _age(entry, now) or timedelta()
            minutes = max(1, int(elapsed.total_seconds() // 60))
            when = (
                labels["minute_ago"]
                if minutes == 1
                else labels["minutes_ago"].format(minutes=minutes)
            )
            for song in entry["songs"]:
                artist = clean_track_field(song.get("artist", ""))
                title = clean_track_field(song.get("title", ""))
                lines.append(f"- {artist} - {title} ({when})")

        spoken = [
            entry.get("commentary", "").strip()
            for entry in entries
            if entry.get("commentary", "").strip()
        ]
        if spoken:
            lines.extend(["", labels["said"]])
            lines.extend(f"- {text}" for text in spoken)

        return "\n".join(lines)

    # -- persistence -------------------------------------------------------
    # The two _locked helpers assume the caller already holds the lock.

    def _persists(self) -> bool:
        """True when the window is allowed to reach the disk."""
        return is_enabled() and _memory_config().get("persist", True)

    def _load_locked(self) -> None:
        """Read the persisted window once, on first use."""
        if self._loaded:
            return
        self._loaded = True
        if not self._persists():
            return
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._entries = [e for e in data if isinstance(e, dict) and "at" in e]
        except Exception as e:
            logger.warning("Could not read history from %s: %s", self._path, e)

    def _save_locked(self) -> None:
        """Write the window out; a failure here must not break the session."""
        if not self._persists():
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(self._entries, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception as e:
            logger.warning("Could not save history to %s: %s", self._path, e)

    def _prune_locked(self) -> None:
        """Drop what has aged out of the window."""
        now = datetime.now()
        window = timedelta(minutes=_memory_config().get("window_minutes", DEFAULT_WINDOW_MINUTES))
        self._entries = [e for e in self._entries if _within(e, now, window)]


def _age(entry: Dict, now: datetime) -> Optional[timedelta]:
    """How long ago an entry was recorded, or None when its stamp is unusable."""
    try:
        return now - datetime.fromisoformat(entry["at"])
    except (KeyError, TypeError, ValueError):
        return None


def _within(entry: Dict, now: datetime, window: timedelta) -> bool:
    """True when the entry is recent enough to still be worth remembering."""
    age = _age(entry, now)
    return age is not None and age <= window


# The shared window used by the running server. Tests build their own.
history = SessionHistory()
