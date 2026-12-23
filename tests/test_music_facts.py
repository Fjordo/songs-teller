from unittest.mock import Mock

import requests

from songs_teller import wikipedia
from songs_teller.config import config
from songs_teller.music_facts import MusicFacts, _match_recording, _track_key

MBID = "7e4f46ca-d219-4efb-8db7-0c650c91143f"


def _recording(title="Time", artist="Pink Floyd", recording_id=MBID):
    return {
        "id": recording_id,
        "title": title,
        "artist-credit": [{"name": artist}],
        "first-release-date": "1973-03-01",
    }


def test_search_result_requires_an_unambiguous_artist_and_version():
    data = {
        "count": 3,
        "recordings": [
            _recording(title="Time (live)"),
            _recording(artist="David Bowie"),
            _recording(),
        ],
    }
    assert _match_recording(data, "Pink Floyd", "TIME") == (MBID, "1973")
    assert _match_recording(data, "Pink Floyd", "Time (remastered)") is None

    data["count"] += 1
    data["recordings"].append(_recording(recording_id="02d34f17-0240-49eb-be89-6e59b4059649"))
    assert _match_recording(data, "Pink Floyd", "Time") is None


def test_metadata_cache_survives_restart_and_excludes_aired_facts(tmp_path, monkeypatch):
    monkeypatch.setitem(config, "musicbrainz", True)
    monkeypatch.setitem(config, "language", "en")
    response = Mock()
    response.json.return_value = {"count": 1, "recordings": [_recording()]}
    get = Mock(return_value=response)
    monkeypatch.setattr("songs_teller.music_facts.requests.get", get)
    path, notes = tmp_path / "cache.sqlite3", tmp_path / "no-notes.json"
    songs = [{"artist": "Pink Floyd", "title": "Time"}]

    facts = MusicFacts(path, notes)
    facts.prefetch("Pink Floyd", "Time")
    facts._executor.shutdown(wait=True)
    reopened = MusicFacts(path, notes)
    reopened.prefetch("Pink Floyd", "Time")
    reopened._executor.shutdown(wait=True)

    get.assert_called_once()
    (fact,) = reopened.for_set(songs, [])
    assert "1973" in fact.text
    assert fact.source.endswith(MBID)
    assert reopened.for_set(songs, [fact.id]) == []


def test_unavailable_catalog_does_not_cache_a_miss_or_block_generation(tmp_path, monkeypatch):
    monkeypatch.setitem(config, "musicbrainz", True)
    get = Mock(side_effect=requests.Timeout())
    monkeypatch.setattr("songs_teller.music_facts.requests.get", get)
    facts = MusicFacts(tmp_path / "cache.sqlite3", tmp_path / "no-notes.json")
    facts.prefetch("Pink Floyd", "Time")
    facts._executor.shutdown(wait=True)

    facts._lookup("Pink Floyd", "Money", _track_key("Pink Floyd", "Money"))
    get.assert_called_once()
    assert not facts._path.exists()
    assert facts.for_set([{"artist": "Pink Floyd", "title": "Time"}], []) == []


def test_wikipedia_fetches_song_history_from_the_matching_artist(monkeypatch):
    response = Mock()
    song = {"pageid": 12, "lastrevid": 20, "title": "Time (Pink Floyd song)"}
    response.json.side_effect = [
        {"query": {"pages": [
            {"title": "Time", "pageprops": {"disambiguation": ""}, "extract": "Time may refer to a song."},
            {"title": "Time (song)", "extract": '"Time" is a song by David Bowie. Pink Floyd covered it.'},
            {**song, "extract": '"Time" is a song by Pink Floyd.'},
        ]}},
        {"query": {"pages": [
            {**song, "extract": '"Time" is a song by Pink Floyd.\n\n== Background ==\n'
             "Alan Parsons recorded the clocks separately. The clocks were..."},
        ]}},
    ]
    get = Mock(return_value=response)
    monkeypatch.setattr(wikipedia.requests, "get", get)

    assert wikipedia.lookup("Pink Floyd", "Time - 2011 Remaster") == (
        12, 20, "work", '"Time" is a song by Pink Floyd. Alan Parsons recorded the clocks separately.',
    )
    assert get.call_args[1]["params"]["pageids"] == 12


def test_wikipedia_cache_supplies_an_unused_source_to_the_model(tmp_path, monkeypatch):
    monkeypatch.setitem(config, "wikipedia", True)
    monkeypatch.setitem(config, "musicbrainz", False)
    lookup = Mock(return_value=(12, 20, "work", "Alan Parsons recorded the clocks separately."))
    monkeypatch.setattr(wikipedia, "lookup", lookup)
    path, notes = tmp_path / "cache.sqlite3", tmp_path / "no-notes.json"
    songs = [{"artist": "Pink Floyd", "title": "Time"}]

    facts = MusicFacts(path, notes)
    facts.prefetch("Pink Floyd", "Time")
    facts._wiki_executor.shutdown(wait=True)
    reopened = MusicFacts(path, notes)
    reopened.prefetch("Pink Floyd", "Time")
    reopened._wiki_executor.shutdown(wait=True)

    lookup.assert_called_once()
    (fact,) = reopened.for_set(songs, [])
    assert fact.kind == "work"
    assert "Alan Parsons" in fact.text
    assert fact.source.endswith("oldid=20")
    assert reopened.for_set(songs, [fact.id]) == []
