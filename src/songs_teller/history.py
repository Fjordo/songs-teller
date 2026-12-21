"""Recent playlist and a compact record of what went on air this evening."""

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

from songs_teller.config import config
from songs_teller.language import get_context_labels
from songs_teller.text_prep import clean_track_field
from songs_teller.utils import get_project_root

logger = logging.getLogger(__name__)

# How far back the speaker is allowed to remember, and how many sessions of it
# reach the prompt. Four sets is about as much as half an hour holds.
DEFAULT_WINDOW_MINUTES = 30
DEFAULT_MAX_SESSIONS = 4
DEFAULT_EVENING_MINUTES = 360
MAX_RECENT_TRACKS = 16
MAX_EVENING_ARTISTS = 16
MAX_EVENING_TOPICS = 12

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
        memory of the evening.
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
        if commentary:
            entry["aired_at"] = entry["at"]
        if not is_enabled():
            # Switched off means switched off: nothing is kept, on disk either.
            return entry
        entry["id"] = uuid4().hex

        with self._lock:
            self._load_locked()
            self._entries.append(entry)
            self._prune_locked()
            self._save_locked()
        return entry

    def attach_commentary(self, entry: Dict, commentary: str) -> None:
        """Associate a confirmed broadcast with an entry returned by remember."""
        self.mark_aired(entry.get("id"), commentary, "", [])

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
        fresh = self._entries_before(now, window, exclude)
        return fresh[-max_sessions:] if max_sessions else fresh

    def _entries_before(
        self, now: datetime, window: timedelta, exclude: Optional[Dict]
    ) -> List[Dict]:
        cutoff = exclude.get("at") if exclude else None
        with self._lock:
            self._load_locked()
            return [
                dict(entry)
                for entry in self._entries
                if entry is not exclude
                and _within(entry, now, window)
                and (cutoff is None or entry["at"] <= cutoff)
            ]

    def aired_fact_ids(self, exclude: Optional[Dict] = None) -> List[str]:
        if not is_enabled():
            return []
        return [
            fact_id
            for entry in _aired(self._entries_before(datetime.now(), _evening_window(), exclude))
            for fact_id in entry.get("fact_ids", [])
        ]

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
        evening = self._entries_before(now, _evening_window(), exclude)
        if not evening and not entries:
            return ""

        labels = get_context_labels()
        lines = [labels["header"]]
        tracks = []

        for entry in entries:
            elapsed = _age(entry, now) or timedelta()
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
        aired = _aired(evening)
        topics = dict.fromkeys(entry["topic"] for entry in reversed(aired) if entry.get("topic"))
        if topics:
            lines.append(f'{labels["topics"]} {" / ".join(list(topics)[:MAX_EVENING_TOPICS])}')
        if aired and aired[-1].get("commentary"):
            lines.extend(["", labels["said"], aired[-1]["commentary"]])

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
        window = _evening_window()
        self._entries = [e for e in self._entries if _within(e, now, window)]


def _aired(entries: List[Dict]) -> List[Dict]:
    # Older records did not distinguish generation and playback.
    return sorted(
        (entry for entry in entries if entry.get("aired_at")),
        key=lambda entry: entry["aired_at"],
    )


def _evening_window() -> timedelta:
    options = _memory_config()
    return timedelta(minutes=max(
        options.get("window_minutes", DEFAULT_WINDOW_MINUTES),
        options.get("evening_minutes", DEFAULT_EVENING_MINUTES),
    ))


def _age(entry: Dict, now: datetime) -> Optional[timedelta]:
    """How long ago an entry was recorded, or None when its stamp is unusable."""
    try:
        return now - datetime.fromisoformat(entry["at"])
    except (KeyError, TypeError, ValueError):
        return None


def _within(entry: Dict, now: datetime, window: timedelta) -> bool:
    """True when the entry is recent enough to still be worth remembering."""
    age = _age(entry, now)
    return age is not None and timedelta() <= age <= window


# The shared window used by the running server. Tests build their own.
history = SessionHistory()
