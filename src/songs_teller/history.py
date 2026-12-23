"""Recent playlist and a compact record of what went on air this evening."""

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Tuple
from uuid import uuid4

from songs_teller.config import config
from songs_teller.language import get_context_labels
from songs_teller.text_prep import clean_track_field
from songs_teller.utils import get_project_root

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_MINUTES = 30
DEFAULT_MAX_SESSIONS = 4
DEFAULT_EVENING_MINUTES = 360
MAX_RECENT_TRACKS = 16
MAX_EVENING_ARTISTS = 16
MAX_EVENING_TOPICS = 12

HISTORY_FILE = "history.json"


class CommentaryContext(NamedTuple):
    text: str = ""
    aired_fact_ids: FrozenSet[str] = frozenset()


def _memory_config() -> Dict:
    """Return the ``memory`` section of the configuration."""
    section = config.get("memory")
    return section if isinstance(section, dict) else {}


def is_enabled() -> bool:
    """True when the speaker is allowed to remember the earlier sets."""
    return bool(_memory_config().get("enabled", True))


def is_persisted() -> bool:
    """Whether speaker memory may be written to disk."""
    return is_enabled() and bool(_memory_config().get("persist", True))


def memory_windows() -> Tuple[int, int]:
    """Return the track and broadcast windows, in minutes."""
    options = _memory_config()
    return (
        options.get("window_minutes", DEFAULT_WINDOW_MINUTES),
        options.get("evening_minutes", DEFAULT_EVENING_MINUTES),
    )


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
    """One history for played tracks and confirmed broadcasts."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path if path is not None else get_project_root() / "data" / HISTORY_FILE
        self._entries: List[Dict] = []
        self._loaded = False
        self._lock = threading.Lock()

    # -- recording ---------------------------------------------------------

    def remember(self, songs: List[Dict[str, str]]) -> Dict:
        """Record the tracks at set close, before generating the script."""
        if not is_enabled():
            return {}
        entry = {
            "id": uuid4().hex,
            "at": datetime.now().isoformat(),
            "songs": [
                {"artist": song.get("artist", ""), "title": song.get("title", "")}
                for song in songs
            ],
        }
        with self._lock:
            self._load_locked()
            self._entries.append(entry)
            self._prune_locked()
            self._save_locked()
        return entry

    def mark_aired(
        self, entry_id: Optional[str], commentary: str, topic: str, fact_ids: List[str]
    ) -> None:
        if not entry_id or not is_enabled():
            return
        with self._lock:
            self._load_locked()
            for entry in self._entries:
                if entry.get("id") == entry_id and not entry.get("aired_at"):
                    entry.update(
                        commentary=commentary, topic=topic, fact_ids=fact_ids,
                        aired_at=datetime.now().isoformat(),
                    )
                    self._save_locked()
                    break

    def clear(self) -> None:
        """Forget everything, on disk as well."""
        with self._lock:
            self._path.with_suffix(".tmp").unlink(missing_ok=True)
            self._path.unlink(missing_ok=True)
            self._entries = []
            self._loaded = True

    # -- reading -----------------------------------------------------------

    def context(
        self, now: Optional[datetime] = None, exclude: Optional[Dict] = None
    ) -> CommentaryContext:
        """Build the prompt and fact exclusions from the same history snapshot."""
        if not is_enabled():
            return CommentaryContext()
        now = now or datetime.now()
        track_minutes, broadcast_minutes = memory_windows()
        track_window = timedelta(minutes=track_minutes)
        broadcast_window = timedelta(minutes=broadcast_minutes)
        cutoff = exclude.get("at") if exclude else None
        current_id = exclude.get("id") if exclude else None
        with self._lock:
            self._load_locked()
            entries = [
                dict(entry)
                for entry in self._entries
                if (current_id is None or entry.get("id") != current_id)
                and (cutoff is None or entry["at"] <= cutoff)
            ]
        recent = [entry for entry in entries if _within(entry["at"], now, track_window)]
        max_sessions = _memory_config().get("max_sessions", DEFAULT_MAX_SESSIONS)
        if max_sessions:
            recent = recent[-max_sessions:]
        evening = [entry for entry in entries if _within(entry["at"], now, broadcast_window)]
        # Older records did not distinguish generation and playback.
        aired = sorted(
            (entry for entry in entries if _within(entry.get("aired_at"), now, broadcast_window)),
            key=lambda entry: entry["aired_at"],
        )
        if not recent and not evening and not aired:
            return CommentaryContext()

        labels = get_context_labels()
        lines = [labels["header"]]
        tracks = []

        for entry in recent:
            elapsed = now - datetime.fromisoformat(entry["at"])
            minutes = max(1, int(elapsed.total_seconds() // 60))
            when = (
                labels["minute_ago"]
                if minutes == 1
                else labels["minutes_ago"].format(minutes=minutes)
            )
            for song in entry.get("songs", []):
                artist = clean_track_field(song.get("artist", ""))
                title = clean_track_field(song.get("title", ""))
                tracks.append(f"- {artist} - {title} ({when})")
        if tracks:
            lines.extend([labels["played"], *tracks[-MAX_RECENT_TRACKS:]])

        artists = dict.fromkeys(
            clean_track_field(song.get("artist", ""))
            for entry in reversed(evening)
            for song in reversed(entry.get("songs", []))
            if song.get("artist")
        )
        if artists:
            lines.append(f'{labels["artists"]} {", ".join(list(artists)[:MAX_EVENING_ARTISTS])}')
        topics = dict.fromkeys(entry["topic"] for entry in reversed(aired) if entry.get("topic"))
        if topics:
            lines.append(f'{labels["topics"]} {" / ".join(list(topics)[:MAX_EVENING_TOPICS])}')
        if aired and aired[-1].get("commentary"):
            lines.extend(["", labels["said"], aired[-1]["commentary"]])

        fact_ids = frozenset(fact_id for entry in aired for fact_id in entry.get("fact_ids", []))
        return CommentaryContext("\n".join(lines), fact_ids)

    # -- persistence -------------------------------------------------------
    # The two _locked helpers assume the caller already holds the lock.

    def _load_locked(self) -> None:
        """Read the persisted window once, on first use."""
        if self._loaded:
            return
        self._loaded = True
        if not is_persisted():
            return
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._entries = [
                        entry for entry in data
                        if isinstance(entry, dict) and isinstance(entry.get("at"), str)
                    ]
        except Exception as e:
            logger.warning("Could not read history from %s: %s", self._path, e)

    def _save_locked(self) -> None:
        """Write the window out; a failure here must not break the session."""
        if not is_persisted():
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            pending = self._path.with_suffix(".tmp")
            pending.write_text(
                json.dumps(self._entries, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            pending.replace(self._path)
        except Exception as e:
            logger.warning("Could not save history to %s: %s", self._path, e)

    def _prune_locked(self) -> None:
        """Drop what has aged out of the window."""
        now = datetime.now()
        track_minutes, broadcast_minutes = memory_windows()
        track_horizon = timedelta(minutes=max(track_minutes, broadcast_minutes))
        broadcast_window = timedelta(minutes=broadcast_minutes)
        self._entries = [
            entry for entry in self._entries
            if _within(entry["at"], now, track_horizon)
            or _within(entry.get("aired_at"), now, broadcast_window)
        ]


def _within(timestamp: Optional[str], now: datetime, window: timedelta) -> bool:
    """True for a valid timestamp inside the window."""
    if timestamp is None:
        return False
    try:
        return timedelta() <= now - datetime.fromisoformat(timestamp) <= window
    except (TypeError, ValueError):
        return False


# The shared window used by the running server. Tests build their own.
history = SessionHistory()
