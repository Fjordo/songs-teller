"""Source notes and rate-limited MusicBrainz lookups for the radio script."""

import json
import logging
import re
import sqlite3
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Dict, Iterable, List, Optional, Set, Tuple

import requests

from songs_teller import __version__, wikipedia
from songs_teller.config import config
from songs_teller.language import get_language
from songs_teller.utils import get_config_path, get_project_root

logger = logging.getLogger(__name__)
SEARCH_URL = "https://musicbrainz.org/ws/2/recording"
USER_AGENT = f"SongsTeller/{__version__} (https://github.com/Fjordo/songs-teller)"
SEARCH_LIMIT = 12
MAX_PENDING = 12
MAX_FACTS = 2
CONTEXT_WAIT = 0.8
HIT_TTL = 30 * 86400
MISS_TTL = 86400

Track = Tuple[str, str]


@dataclass(frozen=True)
class MusicFact:
    id: str
    track: str
    text: str
    source: str
    kind: str = "note"


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _track_key(artist: str, title: str) -> Track:
    # Keep version qualifiers for identification even when the script cleans them up.
    return _normalize(artist), _normalize(title)


def _wikipedia_enabled() -> bool:
    return config.get("wikipedia", config.get("musicbrainz", False))


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _match_recording(data: Dict, artist: str, title: str) -> Optional[Tuple[str, str]]:
    if data["count"] > SEARCH_LIMIT:
        return None
    matches = {}
    for recording in data["recordings"]:
        credit = "".join(
            item.get("name", "") + item.get("joinphrase", "")
            for item in recording.get("artist-credit", [])
        )
        if _track_key(credit, recording.get("title", "")) == _track_key(artist, title):
            matches[recording["id"]] = recording.get("first-release-date") or ""
    if len(matches) != 1:
        return None
    recording_id, date = next(iter(matches.items()))
    if not re.fullmatch(r"[a-f0-9-]{36}", recording_id) or not re.fullmatch(
        r"[0-9]{4}(?:-[0-9]{2}){0,2}", date
    ):
        return None
    return recording_id, date[:4]


class MusicFacts:
    def __init__(self, path: Path, notes_path: Path) -> None:
        self._path = path
        self._notes_path = notes_path
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="musicbrainz")
        self._wiki_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wikipedia")
        self._pending: Set[Track] = set()
        self._wiki_pending: Dict[Track, Future] = {}
        self._lock = Lock()
        self._next_request = 0.0
        self._retry_after = 0.0
        self._wiki_retry_after = 0.0

    def prefetch(self, artist: str, title: str) -> None:
        """Queue a lookup while the track is playing. Never wait for the service."""
        key = _track_key(artist, title)
        if _wikipedia_enabled():
            self._prefetch_context(artist, title, key)
        if not config.get("musicbrainz", False):
            return
        with self._lock:
            if key in self._pending or len(self._pending) >= MAX_PENDING:
                return
            self._pending.add(key)
        try:
            self._executor.submit(self._lookup, artist, title, key)
        except RuntimeError:
            with self._lock:
                self._pending.discard(key)
            logger.debug("MusicBrainz lookup worker is shutting down")

    def _prefetch_context(self, artist: str, title: str, key: Track) -> None:
        with self._lock:
            if key in self._wiki_pending or len(self._wiki_pending) >= MAX_PENDING:
                return
            try:
                future = self._wiki_executor.submit(self._lookup_context, artist, title, key)
            except RuntimeError:
                logger.debug("Wikipedia lookup worker is shutting down")
                return
            self._wiki_pending[key] = future

        def finish(_future: Future) -> None:
            with self._lock:
                self._wiki_pending.pop(key, None)

        future.add_done_callback(finish)

    def _lookup_context(self, artist: str, title: str, key: Track) -> None:
        try:
            if time.monotonic() < self._wiki_retry_after or self._cached_context(key) is not None:
                return
            match = wikipedia.lookup(artist, title)
            expires = int(time.time()) + (HIT_TTL if match else MISS_TTL)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self._path, timeout=0.25)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS wiki_context ("
                    "artist TEXT, title TEXT, page_id INTEGER, revision INTEGER, "
                    "scope TEXT, excerpt TEXT, expires INTEGER, PRIMARY KEY (artist, title))"
                )
                db.execute("DELETE FROM wiki_context WHERE expires <= ?", (int(time.time()),))
                db.execute(
                    "INSERT OR REPLACE INTO wiki_context VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (*key, *(match or (0, 0, "", "")), expires),
                )
        except requests.RequestException as error:
            if error.response is not None and error.response.status_code in (429, 503):
                retry_after = error.response.headers.get("Retry-After", "")
                delay = int(retry_after) if retry_after.isdecimal() else 60
                self._wiki_retry_after = time.monotonic() + delay
            logger.debug("Wikipedia lookup unavailable: %s", error)
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError, IndexError) as error:
            logger.debug("Could not cache Wikipedia context: %s", error)

    def _cached_context(self, key: Track) -> Optional[Tuple[int, int, str, str]]:
        if not self._path.is_file():
            return None
        try:
            with closing(sqlite3.connect(self._path, timeout=0.1)) as db:
                return db.execute(
                    "SELECT page_id, revision, scope, excerpt FROM wiki_context "
                    "WHERE artist = ? AND title = ? AND expires > ?",
                    (*key, int(time.time())),
                ).fetchone()
        except sqlite3.Error as error:
            logger.debug("Could not read Wikipedia cache: %s", error)
            return None

    def _lookup(self, artist: str, title: str, key: Track) -> None:
        try:
            if self._cached(key) is not None or time.monotonic() < self._retry_after:
                return
            time.sleep(max(0, self._next_request - time.monotonic()))
            self._next_request = time.monotonic() + 1.05
            response = requests.get(
                SEARCH_URL,
                params={
                    "query": f"recording:{_quoted(title)} AND artist:{_quoted(artist)}",
                    "fmt": "json",
                    "limit": SEARCH_LIMIT,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=(2, 3),
            )
            response.raise_for_status()
            match = _match_recording(response.json(), artist, title)
            expires = int(time.time()) + (HIT_TTL if match else MISS_TTL)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self._path, timeout=0.1)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS recordings ("
                    "artist TEXT, title TEXT, mbid TEXT, year TEXT, expires INTEGER, "
                    "PRIMARY KEY (artist, title))"
                )
                db.execute("DELETE FROM recordings WHERE expires <= ?", (int(time.time()),))
                db.execute(
                    "INSERT OR REPLACE INTO recordings VALUES (?, ?, ?, ?, ?)",
                    (*key, *(match or ("", "")), expires),
                )
        except requests.RequestException as error:
            retry_after = ""
            if error.response is not None:
                retry_after = error.response.headers.get("Retry-After", "")
            delay = int(retry_after) if retry_after.isdecimal() else 60
            self._retry_after = time.monotonic() + delay
            logger.debug("MusicBrainz lookup unavailable: %s", error)
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
            logger.debug("Could not cache MusicBrainz lookup: %s", error)
        finally:
            with self._lock:
                self._pending.discard(key)

    def _cached(self, key: Track) -> Optional[Tuple[str, str]]:
        if not self._path.is_file():
            return None
        try:
            with closing(sqlite3.connect(self._path, timeout=0.1)) as db:
                return db.execute(
                    "SELECT mbid, year FROM recordings WHERE artist = ? AND title = ? AND expires > ?",
                    (*key, int(time.time())),
                ).fetchone()
        except sqlite3.Error as error:
            logger.debug("Could not read MusicBrainz cache: %s", error)
            return None

    def for_set(self, songs: List[Dict[str, str]], already_aired: Iterable[str]) -> List[MusicFact]:
        """Pick up to two unused sources, preferring notes and musical context."""
        tracks = {_track_key(song["artist"], song["title"]): song for song in reversed(songs)}
        seen = set(already_aired)
        facts = self._notes(tracks, seen)
        if _wikipedia_enabled() and len(facts) < MAX_FACTS:
            context = self._context_for_tracks(tracks, seen)
            if not (facts or context):
                # The API has already replied. Leave a short grace period for a
                # lookup queued just before set close, without waiting on the network.
                with self._lock:
                    pending = [future for key, future in self._wiki_pending.items() if key in tracks]
                if pending:
                    wait(pending, timeout=CONTEXT_WAIT, return_when=FIRST_COMPLETED)
                context = self._context_for_tracks(tracks, seen)
            facts.extend(context[: MAX_FACTS - len(facts)])
        if not facts and config.get("musicbrainz", False):
            for key, song in tracks.items():
                cached = self._cached(key)
                if not cached or not cached[0]:
                    continue
                recording_id, year = cached
                fact_id = f"mb:{recording_id}:first-release"
                if fact_id in seen:
                    continue
                seen.add(fact_id)
                track = f'{song["artist"]} — {song["title"]}'
                text = (
                    f"Prima pubblicazione della registrazione censita da MusicBrainz: {year}."
                    if get_language() == "it"
                    else f"Earliest release listed for this recording in MusicBrainz: {year}."
                )
                facts.append(
                    MusicFact(
                        fact_id, track, text, f"https://musicbrainz.org/recording/{recording_id}",
                        "recording_date",
                    )
                )
                if len(facts) == MAX_FACTS:
                    break
        return facts

    def _context_for_tracks(self, tracks: Dict[Track, Dict[str, str]], seen: Set[str]) -> List[MusicFact]:
        sources = {}
        for key, song in tracks.items():
            cached = self._cached_context(key)
            if not cached or not cached[0]:
                continue
            page_id, revision, scope, excerpt = cached
            fact_id = f"wiki:{page_id}"
            if fact_id not in seen and fact_id not in sources:
                sources[fact_id] = MusicFact(
                    fact_id, f'{song["artist"]} — {song["title"]}', excerpt,
                    f"https://en.wikipedia.org/w/index.php?oldid={revision}", scope,
                )
        return sorted(sources.values(), key=lambda fact: fact.kind != "work")

    def _notes(self, tracks: Dict[Track, Dict[str, str]], seen: Set[str]) -> List[MusicFact]:
        language = get_language()
        facts = []
        try:
            notes = json.loads(self._notes_path.read_text(encoding="utf-8"))
            for note in notes:
                key = _track_key(note["artist"], note["title"])
                if key not in tracks or note["id"] in seen:
                    continue
                facts.append(
                    MusicFact(
                        note["id"],
                        f'{note["artist"]} — {note["title"]}',
                        note[language],
                        note["source"],
                    )
                )
                seen.add(note["id"])
                if len(facts) == MAX_FACTS:
                    break
        except FileNotFoundError:
            pass
        except (OSError, KeyError, TypeError, ValueError) as error:
            logger.warning("Could not read editorial notes: %s", error)
        return facts


music_facts = MusicFacts(
    get_project_root() / "data" / "musicbrainz.sqlite3", get_config_path("music_notes.json")
)
