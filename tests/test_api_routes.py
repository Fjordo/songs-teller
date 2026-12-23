"""
Tests for Flask API routes.
"""

import json
import os
from datetime import datetime
from threading import Event
from unittest.mock import MagicMock, patch

import pytest

from songs_teller import __version__, routes
from songs_teller.routes import current_session


class TestAddSong:
    """Tests for POST /api/session/songs endpoint."""

    def test_add_song_success(self, client, sample_song):
        """Test successfully adding a song to the session."""
        response = client.post(
            "/api/session/songs",
            data=json.dumps(sample_song),
            content_type="application/json",
        )

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        assert data["message"] == "Song added"
        assert data["total_songs"] == 1

        # Verify song was added to session
        assert len(current_session["songs"]) == 1
        assert current_session["songs"][0]["artist"] == sample_song["artist"]
        assert current_session["songs"][0]["title"] == sample_song["title"]
        assert "timestamp" in current_session["songs"][0]
        assert current_session["started_at"] is not None

    def test_add_song_missing_artist(self, client):
        """Test adding a song without artist field."""
        response = client.post(
            "/api/session/songs",
            data=json.dumps({"title": "Time"}),
            content_type="application/json",
        )

        assert response.status_code == 400
        data = json.loads(response.data)
        assert "error" in data
        assert "artist" in data["error"].lower() or "required" in data["error"].lower()

    def test_add_song_missing_title(self, client):
        """Test adding a song without title field."""
        response = client.post(
            "/api/session/songs",
            data=json.dumps({"artist": "Pink Floyd"}),
            content_type="application/json",
        )

        assert response.status_code == 400
        data = json.loads(response.data)
        assert "error" in data
        assert "title" in data["error"].lower() or "required" in data["error"].lower()

    def test_add_song_no_json(self, client):
        """Test adding a song without JSON data."""
        response = client.post("/api/session/songs", data="not json")

        assert response.status_code == 400
        data = json.loads(response.data)
        assert "error" in data

    def test_add_song_duplicate(self, client, sample_song):
        """Test adding a duplicate song."""
        # Add song first time
        response1 = client.post(
            "/api/session/songs",
            data=json.dumps(sample_song),
            content_type="application/json",
        )
        assert response1.status_code == 200

        # Try to add same song again
        response2 = client.post(
            "/api/session/songs",
            data=json.dumps(sample_song),
            content_type="application/json",
        )

        assert response2.status_code == 200
        data = json.loads(response2.data)
        assert data["status"] == "skipped"
        assert data["message"] == "Song already in session"
        assert data["total_songs"] == 1  # Still only one song

    def test_add_song_artist_too_long(self, client):
        """Test that artist exceeding MAX_FIELD_LENGTH is rejected."""
        response = client.post(
            "/api/session/songs",
            data=json.dumps({"artist": "A" * 201, "title": "Valid"}),
            content_type="application/json",
        )
        assert response.status_code == 400
        data = json.loads(response.data)
        assert "error" in data
        assert "200" in data["error"]

    def test_add_song_title_too_long(self, client):
        """Test that title exceeding MAX_FIELD_LENGTH is rejected."""
        response = client.post(
            "/api/session/songs",
            data=json.dumps({"artist": "Valid", "title": "T" * 201}),
            content_type="application/json",
        )
        assert response.status_code == 400

    def test_add_song_at_max_length_accepted(self, client):
        """Exactly MAX_FIELD_LENGTH characters should be accepted."""
        response = client.post(
            "/api/session/songs",
            data=json.dumps({"artist": "A" * 200, "title": "T" * 200}),
            content_type="application/json",
        )
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"

    def test_add_multiple_songs(self, client, sample_songs):
        """Test adding multiple different songs."""
        for song in sample_songs:
            response = client.post(
                "/api/session/songs",
                data=json.dumps(song),
                content_type="application/json",
            )
            assert response.status_code == 200

        assert len(current_session["songs"]) == len(sample_songs)


class TestSessionSnapshot:
    """Tests for GET /api/session endpoint."""

    def test_get_status_empty_session(self, client):
        """Test getting status of empty session."""
        response = client.get("/api/session")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["song_count"] == 0
        assert data["started_at"] is None
        assert data["last_updated"] is None
        assert data["songs"] == []

    def test_get_status_with_songs(self, client, sample_songs):
        """Test getting status of session with songs."""
        # Add some songs
        for song in sample_songs:
            client.post(
                "/api/session/songs",
                data=json.dumps(song),
                content_type="application/json",
            )

        response = client.get("/api/session")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["song_count"] == len(sample_songs)
        assert data["started_at"] is not None
        assert data["last_updated"] is not None
        assert len(data["songs"]) == len(sample_songs)


class TestCommentSession:
    """Tests for POST /api/session/comment endpoint."""

    @patch("songs_teller.routes.process_with_llm")
    def test_the_set_is_handed_to_the_llm_and_cleared(self, mock_llm, client, sample_songs):
        for song in sample_songs:
            client.post(
                "/api/session/songs",
                data=json.dumps(song),
                content_type="application/json",
            )

        response = client.post(
            "/api/session/comment",
            data=json.dumps({}),
            content_type="application/json",
        )

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        assert data["songs_commented"] == len(sample_songs)

        # The set is emptied before the commentary is anywhere near ready
        assert len(current_session["songs"]) == 0
        assert current_session["started_at"] is None
        assert current_session["last_updated"] is None

        if routes._last_llm_thread:
            routes._last_llm_thread.join(timeout=5.0)
        mock_llm.assert_called_once()
        assert len(mock_llm.call_args[0][0]) == len(sample_songs)

    @patch("songs_teller.routes.process_with_llm")
    @patch("songs_teller.routes.take_buffered_audio")
    @patch("songs_teller.routes.play_and_delete", return_value=True)
    def test_opening_flag_reaches_buffered_playback_and_llm(
        self, mock_play, mock_take, mock_llm, client, sample_song, monkeypatch
    ):
        receipt = {"entry_id": "previous"}
        mock_take.return_value = ("previous.wav", receipt)
        aired = Event()
        record_playback = MagicMock(side_effect=lambda receipt: aired.set())
        monkeypatch.setattr(routes, "record_playback", record_playback)

        client.post("/api/session/songs", json=sample_song)
        response = client.post("/api/session/comment", json={"play_opening_audio": True})

        assert response.status_code == 200
        assert aired.wait(timeout=5.0)
        routes._last_llm_thread.join(timeout=5.0)
        mock_play.assert_called_once_with("previous.wav", play_opening_audio=True)
        record_playback.assert_called_once_with(receipt)
        assert mock_llm.call_args.kwargs["play_opening_audio"] is True

    @patch("songs_teller.routes.process_with_llm")
    def test_an_empty_set_is_not_worth_commenting(self, mock_llm, client):
        response = client.post(
            "/api/session/comment",
            data=json.dumps({}),
            content_type="application/json",
        )

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        assert data["songs_commented"] == 0
        mock_llm.assert_not_called()

    @patch("songs_teller.routes.process_with_llm")
    def test_a_body_is_optional(self, mock_llm, client, sample_song):
        """Il muter manda un body, curl spesso no: nessuno dei due deve rompersi."""
        client.post(
            "/api/session/songs",
            data=json.dumps(sample_song),
            content_type="application/json",
        )

        response = client.post("/api/session/comment")

        assert response.status_code == 200
        assert json.loads(response.data)["songs_commented"] == 1
        if routes._last_llm_thread:
            routes._last_llm_thread.join(timeout=5.0)


class TestDiscardSession:
    """Tests for DELETE /api/session endpoint."""

    @patch("songs_teller.routes.process_with_llm")
    def test_the_set_is_dropped_without_reaching_the_llm(
        self, mock_llm, client, sample_songs
    ):
        for song in sample_songs:
            client.post(
                "/api/session/songs",
                data=json.dumps(song),
                content_type="application/json",
            )

        response = client.delete("/api/session")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        assert data["songs_discarded"] == len(sample_songs)

        assert len(current_session["songs"]) == 0
        assert current_session["started_at"] is None
        mock_llm.assert_not_called()

    def test_discarding_nothing_is_not_an_error(self, client):
        response = client.delete("/api/session")

        assert response.status_code == 200
        assert json.loads(response.data)["songs_discarded"] == 0


class TestAuthentication:
    """Tests for optional API key authentication."""

    @patch.dict(os.environ, {"API_KEY": "test-secret-key"})
    def test_missing_key_returns_401(self, client):
        """Requests without X-Api-Key header are rejected when API_KEY is set."""
        response = client.get("/api/session")
        assert response.status_code == 401
        data = json.loads(response.data)
        assert data["error"] == "Unauthorized"

    @patch.dict(os.environ, {"API_KEY": "test-secret-key"})
    def test_valid_key_passes(self, client):
        """Requests with the correct X-Api-Key header are accepted."""
        response = client.get(
            "/api/session",
            headers={"X-Api-Key": "test-secret-key"},
        )
        assert response.status_code == 200

    @patch.dict(os.environ, {"API_KEY": "test-secret-key"})
    def test_wrong_key_returns_401(self, client):
        """Requests with an incorrect key are rejected."""
        response = client.get(
            "/api/session",
            headers={"X-Api-Key": "wrong-key"},
        )
        assert response.status_code == 401

    def test_no_auth_without_env_var(self, client):
        """When API_KEY is not set the server accepts requests without a key."""
        env = {k: v for k, v in os.environ.items() if k != "API_KEY"}
        with patch.dict(os.environ, env, clear=True):
            response = client.get("/api/session")
        assert response.status_code == 200


class TestHealth:
    """Tests for GET /api/health endpoint."""

    def test_health_reports_the_running_version(self, client):
        response = client.get("/api/health")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "ok"
        assert data["version"] == __version__

    @patch.dict(os.environ, {"API_KEY": "test-secret-key"})
    def test_health_answers_without_a_key(self, client):
        """Il probe deve distinguere un server spento da una chiave sbagliata."""
        response = client.get("/api/health")

        assert response.status_code == 200


class TestForgetHistory:
    """Tests for DELETE /api/history endpoint."""

    @patch("songs_teller.routes.history")
    def test_the_window_is_cleared(self, mock_history, client):
        response = client.delete("/api/history")

        assert response.status_code == 200
        assert json.loads(response.data)["status"] == "success"
        mock_history.clear.assert_called_once_with()

    @patch("songs_teller.routes.history")
    def test_a_broken_history_does_not_leak_details(self, mock_history, client):
        mock_history.clear.side_effect = Exception("db://secret@host/db")

        response = client.delete("/api/history")

        assert response.status_code == 500
        assert "secret" not in json.loads(response.data)["message"]


class TestUnloadLLM:
    """Tests for POST /api/llm/unload endpoint."""

    @patch("songs_teller.routes.force_unload_model")
    def test_the_local_model_is_unloaded(self, mock_unload, client):
        mock_unload.return_value = True

        with patch.dict(routes.config, {"mode": "local"}):
            response = client.post("/api/llm/unload")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["status"] == "success"
        mock_unload.assert_called_once()

    @patch("songs_teller.routes.force_unload_model")
    def test_google_mode_has_nothing_to_unload(self, mock_unload, client):
        """Prima rispondeva 500 dopo aver bussato a un Ollama inesistente."""
        with patch.dict(routes.config, {"mode": "google"}):
            response = client.post("/api/llm/unload")

        assert response.status_code == 409
        assert "google" in json.loads(response.data)["message"]
        mock_unload.assert_not_called()

    @patch("songs_teller.routes.force_unload_model")
    def test_an_unreachable_ollama_is_an_upstream_failure(self, mock_unload, client):
        mock_unload.return_value = False

        with patch.dict(routes.config, {"mode": "local"}):
            response = client.post("/api/llm/unload")

        assert response.status_code == 502
        data = json.loads(response.data)
        assert data["status"] == "error"
        assert "fail" in data["message"].lower()

    @patch("songs_teller.routes.force_unload_model")
    def test_an_exception_does_not_leak_details(self, mock_unload, client):
        mock_unload.side_effect = Exception("Connection error db://secret@host/db")

        with patch.dict(routes.config, {"mode": "local"}):
            response = client.post("/api/llm/unload")

        assert response.status_code == 500
        data = json.loads(response.data)
        assert data["status"] == "error"
        assert "secret" not in data["message"]
