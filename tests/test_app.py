"""
Tests for Flask application creation and configuration.
"""

import pytest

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
        assert "/api/song" in rules
        assert "/api/session/reset" in rules
        assert "/api/session/status" in rules
        assert "/api/llm/context/reset" in rules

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
