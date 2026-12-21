"""
Tests for narration shaping — prompt building and length budgets.
"""

import pytest

from songs_teller import narration
from songs_teller.config import config


@pytest.fixture
def clean_config():
    """Run against a config we fully control, then restore the shared one."""
    snapshot = dict(config)
    config.clear()
    yield config
    config.clear()
    config.update(snapshot)


class TestResolveNarrationLength:
    """Tests for resolve_narration_length."""

    def test_default_is_medium(self, clean_config):
        assert narration.resolve_narration_length() == narration.NARRATION_LENGTHS["medium"]

    @pytest.mark.parametrize("name", ["short", "medium", "long", "extended"])
    def test_each_length_resolves(self, clean_config, name):
        clean_config["narration_length"] = name
        assert narration.resolve_narration_length() == narration.NARRATION_LENGTHS[name]

    def test_unknown_length_falls_back(self, clean_config):
        clean_config["narration_length"] = "epic"
        budget = narration.resolve_narration_length()
        assert budget == narration.NARRATION_LENGTHS[narration.DEFAULT_NARRATION_LENGTH]

    def test_budgets_grow_with_duration(self):
        tiers = ("short", "medium", "long", "extended")
        seconds = [narration.NARRATION_LENGTHS[n]["seconds"] for n in tiers]
        words = [narration.NARRATION_LENGTHS[n]["max_words"] for n in tiers]
        assert seconds == sorted(seconds)
        assert words == sorted(words)


class TestFormatSongList:
    """Tests for format_song_list."""

    def test_tagging_noise_is_stripped(self):
        songs = [
            {"artist": "Radiohead", "title": "Karma Police (Remastered 2011)"},
            {"artist": "Queen", "title": "Bohemian Rhapsody - Official Video"},
        ]
        assert narration.format_song_list(songs) == (
            "- Radiohead - Karma Police\n- Queen - Bohemian Rhapsody"
        )

    def test_empty_list(self):
        assert narration.format_song_list([]) == ""


class TestBuildPrompt:
    """Tests for build_prompt."""

    @pytest.fixture
    def template(self, tmp_path, monkeypatch):
        path = tmp_path / "prompt.test.txt"
        path.write_text(
            "Durata {target_seconds} secondi, max {max_words} parole.\n"
            "{recent_context}\n{songs_list}",
            encoding="utf-8",
        )
        monkeypatch.setattr(narration, "get_config_path", lambda name: path)
        return path

    def test_all_placeholders_filled(self, clean_config, template, sample_songs):
        clean_config["narration_length"] = "short"
        prompt = narration.build_prompt(sample_songs)
        budget = narration.NARRATION_LENGTHS["short"]

        assert "{target_seconds}" not in prompt
        assert "{max_words}" not in prompt
        assert "{songs_list}" not in prompt
        # Read off the table rather than copied from it: the budgets move when
        # the speaking rate is retuned, and a test that hardcodes them only
        # ever reports that somebody changed a number on purpose.
        assert (
            f"Durata {budget['seconds']} secondi, max {budget['max_words']} parole."
            in prompt
        )
        assert "- Pink Floyd - Time" in prompt

    def test_length_changes_the_prompt(self, clean_config, template, sample_songs):
        clean_config["narration_length"] = "long"
        prompt = narration.build_prompt(sample_songs)
        budget = narration.NARRATION_LENGTHS["long"]
        assert (
            f"Durata {budget['seconds']} secondi, max {budget['max_words']} parole."
            in prompt
        )

    def test_recent_context_is_placed_in_the_template(
        self, clean_config, template, sample_songs
    ):
        prompt = narration.build_prompt(
            sample_songs, recent_context="Brani gia suonati:\n- Blur - Song 2"
        )
        assert "- Blur - Song 2" in prompt

    def test_no_context_leaves_no_placeholder_behind(
        self, clean_config, template, sample_songs
    ):
        assert narration.CONTEXT_PLACEHOLDER not in narration.build_prompt(sample_songs)

    def test_a_template_without_the_placeholder_is_flagged(
        self, clean_config, tmp_path, monkeypatch, sample_songs, caplog
    ):
        """A custom persona prompt would drop the memory in silence otherwise."""
        path = tmp_path / "prompt.custom.txt"
        path.write_text("{songs_list}", encoding="utf-8")
        monkeypatch.setattr(narration, "get_config_path", lambda name: path)

        with caplog.at_level("WARNING"):
            narration.build_prompt(sample_songs, recent_context="- Blur - Song 2")

        assert narration.CONTEXT_PLACEHOLDER in caplog.text


class TestLoadPromptTemplate:
    """Tests for load_prompt_template."""

    def test_missing_file_returns_default(self, clean_config, tmp_path, monkeypatch):
        monkeypatch.setattr(
            narration, "get_config_path", lambda name: tmp_path / "nope.txt"
        )
        assert narration.load_prompt_template() == narration.DEFAULT_PROMPT_TEMPLATE

    def test_italian_prompt_is_the_default_language_file(self, clean_config):
        """The shipped it prompt must exist and carry every placeholder."""
        clean_config["language"] = "it"
        template = narration.load_prompt_template()
        assert "{songs_list}" in template
        assert "{target_seconds}" in template
        assert "{max_words}" in template
        assert narration.CONTEXT_PLACEHOLDER in template

    def test_english_prompt_carries_the_placeholders_too(self, clean_config):
        clean_config["language"] = "en"
        template = narration.load_prompt_template()
        assert "{songs_list}" in template
        assert "{target_seconds}" in template
        assert "{max_words}" in template
        assert narration.CONTEXT_PLACEHOLDER in template


class TestEnforceLength:
    """Tests for enforce_length."""

    def test_short_answer_untouched(self, clean_config):
        clean_config["narration_length"] = "medium"
        content = "Una frase breve.\n\nE un'altra ancora."
        assert narration.enforce_length(content) == content

    def test_overlong_answer_trimmed_on_a_sentence_boundary(self, clean_config):
        clean_config["narration_length"] = "short"
        hard_limit = int(
            narration.NARRATION_LENGTHS["short"]["max_words"] * narration.TRIM_TOLERANCE
        )
        # Five words a sentence, so comfortably past the limit whatever it is.
        sentences = hard_limit // 5 + 5
        content = " ".join(
            ["Parola di prova numero {}.".format(i) for i in range(sentences)]
        )
        result = narration.enforce_length(content)

        assert len(result.split()) <= hard_limit
        assert result.endswith(".")

    def test_whitespace_is_stripped(self, clean_config):
        assert narration.enforce_length("  Ciao a tutti.  ") == "Ciao a tutti."
