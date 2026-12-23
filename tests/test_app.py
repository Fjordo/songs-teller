"""
Tests for Flask application creation and configuration.
"""

import re
from unittest.mock import patch

import pytest

from songs_teller import api
from songs_teller.api import create_app, parse_args


class TestCreateApp:
    """Tests for create_app function."""

    def test_create_app(self):
        """Test that create_app returns a Flask application."""
        app = create_app()
        assert app is not None
        assert app.config["TESTING"] == False  # Default config

    def test_create_app_routes_registered(self):
        """Test that routes are registered in the app."""
        app = create_app()
        # Check that routes are registered
        rules = [str(rule) for rule in app.url_map.iter_rules()]
        assert "/api/health" in rules
        assert "/api/session/songs" in rules
        assert "/api/session" in rules
        assert "/api/session/comment" in rules
        assert "/api/history" in rules
        assert "/api/llm/unload" in rules

    def test_create_app_config_loaded(self):
        """Test that configuration is loaded when app is created."""
        app = create_app()
        # App should be created without errors even if config file doesn't exist
        assert app is not None


class TestParseArgs:
    """The memory switch is a command-line decision, not a config edit."""

    def test_nothing_given_leaves_the_config_alone(self):
        assert parse_args([]).memory is None

    def test_memory_can_be_turned_on(self):
        assert parse_args(["--memory"]).memory is True

    def test_memory_can_be_turned_off(self):
        assert parse_args(["--no-memory"]).memory is False

    def test_both_switches_are_refused(self):
        with pytest.raises(SystemExit):
            parse_args(["--memory", "--no-memory"])


class TestStartupBanner:
    """Il banner esiste per rispondere prima che tu debba chiedere."""

    def test_a_setting_nobody_labelled_still_appears(self):
        """Aggiungere una chiave a config.json non deve nasconderla dal banner."""
        rows = api._setting_rows({"chiave_mai_vista": "valore"}, already_shown=())
        assert rows == [("chiave_mai_vista", "valore")]

    def test_settings_already_said_are_not_repeated(self):
        rows = api._setting_rows({"llm_model": "x", "thinking_level": "minimal"},
                                 already_shown=("llm_model",))
        assert rows == [("Thinking", "minimal")]

    @pytest.mark.parametrize(
        "value, expected",
        [
            (True, "ON"),
            (False, "OFF"),
            (None, "(not set)"),
            ("minimal", "minimal"),
            ({"a": 1, "b": 2}, "{a=1, b=2}"),
            ({"a": 1, "b": 2, "c": 3, "d": 4}, "{a=1, b=2, c=3, ... (+1)}"),
        ],
    )
    def test_value_rendering(self, value, expected):
        assert api._format_setting(value) == expected

    def test_the_key_is_shown_by_its_tail_only(self, monkeypatch):
        """Il banner finisce nei log e negli screenshot: la chiave intera no."""
        secret = "AIzaSyNONDEVEMAICOMPARIREPERINTERO1234"
        monkeypatch.setenv("GOOGLE_AI_STUDIO_API_KEY", secret)

        rows = dict(api._credential_rows())

        assert rows["Key"] == "...1234"
        assert secret not in "".join(rows.values())

    def test_a_missing_key_says_so(self, monkeypatch):
        monkeypatch.delenv("GOOGLE_AI_STUDIO_API_KEY", raising=False)
        assert dict(api._credential_rows())["Key"] == "MISSING"

    def test_the_env_file_is_named(self, monkeypatch):
        monkeypatch.delenv("GOOGLE_AI_STUDIO_API_KEY", raising=False)
        with patch("songs_teller.api.loaded_dotenv", return_value=r"C:\x\config\.env"):
            assert dict(api._credential_rows())["From"] == r"C:\x\config\.env"

    def test_rows_share_one_column(self, capsys):
        api._print_rows([("Key", "a"), ("Opening audio", "b")])

        lines = capsys.readouterr().out.splitlines()
        assert [line.index("a") for line in lines[:1]] == [
            line.index("b") for line in lines[1:]
        ]

    @patch("songs_teller.api.create_app")
    def test_banner_reports_both_memory_windows_and_persistence(self, mock_create_app, capsys):
        memory = {"window_minutes": 45, "evening_minutes": 240, "persist": False}
        with patch.dict(api.config, {"memory": memory}):
            api.main([])

        assert "Memory: ON | Tracks: 45 min | Broadcasts: 240 min | Disk: OFF" in capsys.readouterr().out

    @patch("songs_teller.api.create_app")
    def test_google_model_and_thinking_level_reach_the_banner(self, mock_create_app, capsys, monkeypatch):
        monkeypatch.setenv("GOOGLE_AI_STUDIO_API_KEY", "AIzaSyQualcosa0000WXYZ")
        with patch.dict(api.config,
                        {"mode": "google",
                         "google": {"llm_model": "gemini-3.8-flash",
                                    "thinking_level": "low"}}):
            api.main([])

        out = capsys.readouterr().out
        # The column is as wide as the longest label in the whole banner, so
        # asserting the padding here means a new config key breaks this test.
        assert re.search(r"Thinking: +low", out)
        assert "Google (gemini-3.8-flash)" in out
        assert "...WXYZ" in out


class TestOutputEncoding:
    """Una console cp1252 non deve poter uccidere il server."""

    def _cp1252_stdout(self):
        import io

        return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")

    def test_an_emoji_no_longer_kills_a_cp1252_console(self, monkeypatch):
        stream = self._cp1252_stdout()
        monkeypatch.setattr("sys.stdout", stream)

        with pytest.raises(UnicodeEncodeError):
            stream.write("\U0001f3b5")
            stream.flush()

        api._make_output_encoding_safe()
        stream.write("\U0001f3b5 Song Teller")
        stream.flush()  # nessuna eccezione: il carattere e' sostituito

    def test_a_stream_that_cannot_be_reconfigured_is_left_alone(self, monkeypatch):
        """Sotto pytest, o dietro una pipe, stdout puo' non essere un wrapper."""
        monkeypatch.setattr("sys.stdout", object())
        monkeypatch.setattr("sys.stderr", object())

        api._make_output_encoding_safe()  # non deve sollevare
