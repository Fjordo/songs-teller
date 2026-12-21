"""
Tests for the memory of the night — the rolling window of recent sessions.
"""

import json
from datetime import datetime, timedelta

import pytest

from songs_teller.config import config
from songs_teller.history import SessionHistory, is_enabled, set_enabled


@pytest.fixture
def clean_config():
    """Run against a config we fully control, then restore the shared one."""
    snapshot = dict(config)
    config.clear()
    config["language"] = "it"
    yield config
    config.clear()
    config.update(snapshot)


@pytest.fixture
def store(tmp_path, clean_config):
    """A history that persists into a temporary directory."""
    return SessionHistory(path=tmp_path / "history.json")


def _aged(store, entry, minutes):
    """Backdate an entry, the way real time would have."""
    entry["at"] = (datetime.now() - timedelta(minutes=minutes)).isoformat()
    return entry


class TestRemember:
    """Tests for recording sessions."""

    def test_songs_are_recorded_before_the_commentary_exists(self, store):
        entry = store.remember([{"artist": "Radiohead", "title": "Karma Police"}])

        assert store.recent() == [entry]
        assert entry["commentary"] == ""

    def test_commentary_is_attached_afterwards(self, store):
        entry = store.remember([{"artist": "Queen", "title": "Bohemian Rhapsody"}])
        store.attach_commentary(entry, "Che set.")

        assert store.recent()[0]["commentary"] == "Che set."

    def test_clear_forgets_everything(self, store):
        store.remember([{"artist": "Queen", "title": "Bohemian Rhapsody"}])
        store.clear()

        assert store.recent() == []


class TestWindow:
    """Only the recent past is worth remembering."""

    def test_entries_older_than_the_window_drop_out(self, store):
        old = _aged(store, store.remember([{"artist": "Abba", "title": "SOS"}]), 45)
        recent = store.remember([{"artist": "Blur", "title": "Song 2"}])

        remembered = store.recent()

        assert recent in remembered
        assert old not in remembered

    def test_window_is_configurable(self, store, clean_config):
        clean_config["memory"] = {"window_minutes": 90}
        old = _aged(store, store.remember([{"artist": "Abba", "title": "SOS"}]), 45)

        assert old in store.recent()

    def test_only_the_last_sessions_reach_the_prompt(self, store, clean_config):
        clean_config["memory"] = {"max_sessions": 2}
        for title in ("One", "Two", "Three"):
            store.remember([{"artist": "Band", "title": title}])

        titles = [e["songs"][0]["title"] for e in store.recent()]
        assert titles == ["Two", "Three"]

    def test_current_session_can_be_excluded(self, store):
        earlier = store.remember([{"artist": "Abba", "title": "SOS"}])
        current = store.remember([{"artist": "Blur", "title": "Song 2"}])

        assert store.recent(exclude=current) == [earlier]


class TestFormatContext:
    """Tests for the block that reaches the prompt."""

    def test_empty_memory_yields_no_block(self, store):
        assert store.format_context() == ""

    def test_played_songs_and_spoken_text_are_listed(self, store):
        entry = store.remember([{"artist": "Radiohead", "title": "Karma Police"}])
        store.attach_commentary(entry, "Storia del video girato in una notte.")
        _aged(store, entry, 12)

        block = store.format_context()

        assert "Radiohead - Karma Police" in block
        assert "12 minuti fa" in block
        assert "Storia del video girato in una notte." in block

    def test_tagging_noise_is_stripped(self, store):
        store.remember([{"artist": "Queen", "title": "Bohemian Rhapsody (Remastered 2011)"}])

        assert "Remastered" not in store.format_context()

    def test_a_single_minute_is_not_plural(self, store):
        store.remember([{"artist": "Blur", "title": "Song 2"}])

        assert "un minuto fa" in store.format_context()

    def test_labels_follow_the_language(self, store, clean_config):
        clean_config["language"] = "en"
        _aged(store, store.remember([{"artist": "Blur", "title": "Song 2"}]), 12)

        assert "12 minutes ago" in store.format_context()

    def test_disabled_memory_yields_no_block(self, store, clean_config):
        clean_config["memory"] = {"enabled": False}
        store.remember([{"artist": "Blur", "title": "Song 2"}])

        assert store.format_context() == ""

    def test_evening_topics_outlive_recent_tracks_and_only_one_script_is_reused(self, store):
        earlier = _aged(store, store.remember([{"artist": "Abba", "title": "SOS"}]), 70)
        store.mark_aired(earlier["id"], "Copione precedente.", "La registrazione di SOS", ["sos"])
        later = store.remember([{"artist": "Blur", "title": "Song 2"}])
        store.mark_aired(later["id"], "Copione più recente.", "Dalla ballata al rock", [])

        block = store.format_context()
        assert "Abba - SOS" not in block
        assert "La registrazione di SOS" in block
        assert "Copione precedente" not in block
        assert "Copione più recente" in block
        assert store.aired_fact_ids() == ["sos"]

    def test_late_playback_does_not_restore_cleared_history(self, store):
        entry = store.remember([{"artist": "Blur", "title": "Song 2"}])
        store.clear()
        store.mark_aired(entry["id"], "Copione ormai cancellato.", "Titolo", ["fact"])
        assert store.format_context() == ""
        assert store.aired_fact_ids() == []


class TestSwitch:
    """Tests for the on/off switch behind --memory / --no-memory."""

    def test_enabled_by_default(self, clean_config):
        assert is_enabled() is True

    def test_switch_survives_a_missing_memory_section(self, clean_config):
        set_enabled(False)
        assert is_enabled() is False

    def test_switch_keeps_the_rest_of_the_section(self, clean_config):
        clean_config["memory"] = {"window_minutes": 90}
        set_enabled(False)

        assert clean_config["memory"] == {"window_minutes": 90, "enabled": False}

    def test_disabled_memory_records_nothing(self, store, clean_config):
        set_enabled(False)
        store.remember([{"artist": "Blur", "title": "Song 2"}])

        assert store.recent() == []

    def test_disabled_memory_writes_no_file(self, tmp_path, clean_config):
        set_enabled(False)
        path = tmp_path / "history.json"
        SessionHistory(path=path).remember([{"artist": "Blur", "title": "Song 2"}])

        assert not path.exists()


class TestPersistence:
    """A restart mid-evening must not cost the speaker its memory."""

    def test_window_survives_a_new_instance(self, tmp_path, clean_config):
        path = tmp_path / "history.json"
        first = SessionHistory(path=path)
        entry = first.remember([{"artist": "Blur", "title": "Song 2"}])
        first.attach_commentary(entry, "Che set.")

        reopened = SessionHistory(path=path)

        assert reopened.recent()[0]["commentary"] == "Che set."

    def test_persist_can_be_turned_off(self, tmp_path, clean_config):
        clean_config["memory"] = {"persist": False}
        path = tmp_path / "history.json"
        SessionHistory(path=path).remember([{"artist": "Blur", "title": "Song 2"}])

        assert not path.exists()

    def test_a_corrupt_file_is_survivable(self, tmp_path, clean_config):
        path = tmp_path / "history.json"
        path.write_text("{ not json", encoding="utf-8")

        store = SessionHistory(path=path)
        store.remember([{"artist": "Blur", "title": "Song 2"}])

        assert len(store.recent()) == 1

    def test_entries_without_a_timestamp_are_ignored(self, tmp_path, clean_config):
        path = tmp_path / "history.json"
        path.write_text(json.dumps([{"songs": []}]), encoding="utf-8")

        assert SessionHistory(path=path).recent() == []
