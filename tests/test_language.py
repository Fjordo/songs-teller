"""
Tests for language profile resolution.
"""

import pytest

from songs_teller import language
from songs_teller.config import config


@pytest.fixture
def clean_config():
    """Run against a config we fully control, then restore the shared one."""
    snapshot = dict(config)
    config.clear()
    yield config
    config.clear()
    config.update(snapshot)


class TestGetLanguage:
    """Tests for get_language."""

    def test_default_when_unset(self, clean_config):
        assert language.get_language() == language.DEFAULT_LANGUAGE

    def test_configured_language(self, clean_config):
        clean_config["language"] = "en"
        assert language.get_language() == "en"

    def test_unknown_language_falls_back(self, clean_config):
        clean_config["language"] = "klingon"
        assert language.get_language() == language.DEFAULT_LANGUAGE


class TestGetPromptFile:
    """Tests for get_prompt_file."""

    def test_follows_the_language(self, clean_config):
        clean_config["language"] = "it"
        assert language.get_prompt_file() == "prompt.it.txt"

        clean_config["language"] = "en"
        assert language.get_prompt_file() == "prompt.txt"

    def test_explicit_override_wins(self, clean_config):
        clean_config["language"] = "it"
        clean_config["prompt_file"] = "my_persona.txt"
        assert language.get_prompt_file() == "my_persona.txt"


class TestResolveGoogleVoice:
    """Tests for resolve_google_voice."""

    def test_voice_follows_the_language(self, clean_config):
        clean_config["language"] = "it"
        voice, code = language.resolve_google_voice({})
        assert voice == "it-IT-Chirp3-HD-Charon"
        assert code == "it-IT"

        clean_config["language"] = "en"
        voice, code = language.resolve_google_voice({})
        assert voice == "en-US-Chirp3-HD-Charon"
        assert code == "en-US"

    def test_per_language_config_entry_wins(self, clean_config):
        clean_config["language"] = "it"
        google_config = {
            "voices": {
                "it": {"tts_voice": "it-IT-Chirp3-HD-Kore", "tts_language_code": "it-IT"}
            }
        }
        voice, code = language.resolve_google_voice(google_config)
        assert voice == "it-IT-Chirp3-HD-Kore"
        assert code == "it-IT"

    def test_entry_for_another_language_is_ignored(self, clean_config):
        clean_config["language"] = "it"
        google_config = {"voices": {"en": {"tts_voice": "en-US-Chirp3-HD-Kore"}}}
        voice, _ = language.resolve_google_voice(google_config)
        assert voice == "it-IT-Chirp3-HD-Charon"

    def test_explicit_language_argument_overrides_config(self, clean_config):
        clean_config["language"] = "it"
        voice, code = language.resolve_google_voice({}, language="en")
        assert voice == "en-US-Chirp3-HD-Charon"
        assert code == "en-US"

    def test_legacy_flat_keys_used_for_unprofiled_language(self, clean_config):
        """A language with no profile still honours the old flat keys."""
        google_config = {
            "tts_voice": "de-DE-Neural2-B",
            "tts_language_code": "de-DE",
        }
        stub_profile = {"prompt_file": "prompt.de.txt"}
        language.LANGUAGE_PROFILES["de"] = stub_profile
        try:
            clean_config["language"] = "de"
            voice, code = language.resolve_google_voice(google_config)
            assert voice == "de-DE-Neural2-B"
            assert code == "de-DE"
        finally:
            del language.LANGUAGE_PROFILES["de"]

    def test_fallback_when_nothing_is_configured(self, clean_config):
        language.LANGUAGE_PROFILES["de"] = {"prompt_file": "prompt.de.txt"}
        try:
            clean_config["language"] = "de"
            voice, code = language.resolve_google_voice({})
            assert voice == language.FALLBACK_VOICE
            assert code == language.FALLBACK_LANGUAGE_CODE
        finally:
            del language.LANGUAGE_PROFILES["de"]
