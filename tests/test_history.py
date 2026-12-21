"""Tests for the speaker's track and broadcast history."""

import json
from datetime import datetime, timedelta

import pytest

from songs_teller.config import config
from songs_teller.history import CommentaryContext, SessionHistory, is_enabled, set_enabled


@pytest.fixture
def clean_config(monkeypatch):
    monkeypatch.setitem(config, "memory", {})
    monkeypatch.setitem(config, "language", "it")
    return config


@pytest.fixture
def store(tmp_path, clean_config):
    return SessionHistory(path=tmp_path / "history.json")


def _played(store, artist, title, minutes_ago=0):
    entry = store.remember([{"artist": artist, "title": title}])
    if minutes_ago:
        entry["at"] = (datetime.now() - timedelta(minutes=minutes_ago)).isoformat()
    return entry


def test_songs_are_remembered_before_the_commentary_exists(store):
    entry = _played(store, "Radiohead", "Karma Police")

    assert "Radiohead - Karma Police" in store.context().text
    assert "aired_at" not in entry
    assert "commentary" not in entry


def test_only_confirmed_playback_reaches_context(store):
    entry = _played(store, "Queen", "Bohemian Rhapsody")
    assert not store.context().aired_fact_ids

    store.mark_aired(entry["id"], "Che set.", "Il singolo dei Queen", ["queen-fact"])

    text, facts = store.context()
    assert "Che set." in text
    assert "Il singolo dei Queen" in text
    assert facts == {"queen-fact"}


def test_current_and_later_sets_are_excluded(store):
    _played(store, "Abba", "SOS", minutes_ago=10)
    current = _played(store, "Blur", "Song 2", minutes_ago=5)
    _played(store, "Radiohead", "Karma Police")

    text = store.context(exclude=dict(current)).text
    assert "Abba - SOS" in text
    assert "Blur" not in text
    assert "Radiohead" not in text


def test_only_recent_sessions_supply_track_callbacks(store, clean_config):
    config["memory"] = {"max_sessions": 2}
    for title in ("One", "Two", "Three"):
        _played(store, "Band", title)
    tracks = [line for line in store.context().text.splitlines() if line.startswith("- ")]
    assert tracks == ["- Band - Two (un minuto fa)", "- Band - Three (un minuto fa)"]


def test_track_window_is_configurable(store, clean_config):
    _played(store, "Abba", "SOS", minutes_ago=45)
    _played(store, "Blur", "Song 2")
    assert "Blur - Song 2" in store.context().text
    assert "Abba - SOS" not in store.context().text

    config["memory"] = {"window_minutes": 90}
    assert "Abba - SOS" in store.context().text


def test_broadcast_window_uses_playback_time_with_independent_track_window(store, clean_config):
    config["memory"] = {"window_minutes": 120, "evening_minutes": 20}
    entry = _played(store, "Blur", "Song 2", minutes_ago=90)
    store.mark_aired(entry["id"], "Che set.", "Il singolo dei Blur", ["blur-fact"])

    context = store.context()
    assert "Blur - Song 2" in context.text
    assert "Il singolo dei Blur" in context.text
    assert context.aired_fact_ids == {"blur-fact"}

    later = store.context(now=datetime.now() + timedelta(minutes=25))
    assert "Blur - Song 2" in later.text
    assert "Il singolo dei Blur" not in later.text
    assert not later.aired_fact_ids


def test_evening_topics_outlive_recent_tracks_and_only_one_script_is_reused(store):
    earlier = _played(store, "Abba", "SOS", minutes_ago=70)
    store.mark_aired(earlier["id"], "Copione precedente.", "La registrazione di SOS", ["sos"])
    later = _played(store, "Blur", "Song 2")
    store.mark_aired(later["id"], "Copione più recente.", "Dalla ballata al rock", [])

    text, facts = store.context()
    assert "Abba - SOS" not in text
    assert "La registrazione di SOS" in text
    assert "Copione precedente" not in text
    assert "Copione più recente" in text
    assert facts == {"sos"}


def test_late_playback_does_not_restore_cleared_history(store):
    entry = _played(store, "Blur", "Song 2")
    store.clear()
    store.mark_aired(entry["id"], "Copione ormai cancellato.", "Titolo", ["fact"])
    assert store.context() == CommentaryContext()


@pytest.mark.parametrize("language,expected", [("it", "12 minuti fa"), ("en", "12 minutes ago")])
def test_labels_follow_the_language(store, clean_config, language, expected):
    clean_config["language"] = language
    _played(store, "Blur", "Song 2", minutes_ago=12)
    assert expected in store.context().text


def test_tagging_noise_is_stripped(store):
    _played(store, "Queen", "Bohemian Rhapsody (Remastered 2011)")
    assert "Queen - Bohemian Rhapsody (un minuto fa)" in store.context().text


def test_empty_memory_yields_no_context(store):
    assert store.context() == CommentaryContext()


def test_memory_switch_keeps_the_other_settings(clean_config):
    assert is_enabled()
    set_enabled(False)
    assert not is_enabled()
    config["memory"]["window_minutes"] = 90
    set_enabled(True)
    assert config["memory"] == {"window_minutes": 90, "enabled": True}


def test_disabled_memory_records_nothing_on_disk_or_in_context(store, tmp_path):
    set_enabled(False)
    assert not _played(store, "Blur", "Song 2")
    assert store.context() == CommentaryContext()
    assert not (tmp_path / "history.json").exists()


def test_history_survives_restart(store, tmp_path):
    entry = _played(store, "Blur", "Song 2")
    store.mark_aired(entry["id"], "Che set.", "Titolo", ["fact"])

    reopened = SessionHistory(path=tmp_path / "history.json")
    assert reopened.context() == store.context()


def test_memory_can_stay_in_process_only(store, tmp_path, clean_config):
    config["memory"] = {"persist": False}
    _played(store, "Blur", "Song 2")
    assert "Blur - Song 2" in store.context().text
    assert not (tmp_path / "history.json").exists()


@pytest.mark.parametrize("options", [{"enabled": False}, {"persist": False}])
def test_explicit_clear_removes_previous_history_even_without_persistence(store, tmp_path, options):
    path = tmp_path / "history.json"
    _played(store, "Blur", "Song 2")
    assert path.exists()
    config["memory"] = options

    reopened = SessionHistory(path=path)
    reopened.clear()

    assert not path.exists()
    assert reopened.context() == CommentaryContext()


def test_old_history_supplies_tracks_without_counting_generated_scripts(tmp_path, clean_config):
    path = tmp_path / "history.json"
    path.write_text(json.dumps([{
        "at": datetime.now().isoformat(),
        "songs": [{"artist": "Blur", "title": "Song 2"}],
        "commentary": "This was generated before playback was tracked.",
    }]), encoding="utf-8")

    text, facts = SessionHistory(path=path).context()
    assert "Blur - Song 2" in text
    assert "This was generated" not in text
    assert not facts


@pytest.mark.parametrize("legacy_data", ["{ not json", '[{"songs": []}]'])
def test_invalid_history_does_not_break_new_sets(tmp_path, clean_config, legacy_data):
    path = tmp_path / "history.json"
    path.write_text(legacy_data, encoding="utf-8")
    store = SessionHistory(path=path)
    assert store.context() == CommentaryContext()

    _played(store, "Blur", "Song 2")

    assert "Blur - Song 2" in store.context().text
