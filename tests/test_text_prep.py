"""
Tests for track metadata cleanup and TTS text preparation.
"""

import json

import pytest

from songs_teller import text_prep


class TestCleanTrackField:
    """Tests for clean_track_field."""

    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("Karma Police (Remastered 2011)", "Karma Police"),
            ("Karma Police - Remastered 2011", "Karma Police"),
            ("Bohemian Rhapsody (Official Video)", "Bohemian Rhapsody"),
            ("Blue Monday [HD]", "Blue Monday"),
            ("Enjoy the Silence - Radio Edit", "Enjoy the Silence"),
            ("Song Name | Official Audio", "Song Name"),
            ("Song (2009 Digital Remaster)", "Song"),
            ("Track - Live - Remastered", "Track - Live"),
        ],
    )
    def test_noise_is_stripped(self, raw, expected):
        assert text_prep.clean_track_field(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "(Don't Fear) The Reaper",
            "Sgt. Pepper's Lonely Hearts Club Band (Reprise)",
            "Karma Police",
            "Shine On You Crazy Diamond (Parts I-V)",
        ],
    )
    def test_meaningful_titles_survive(self, raw):
        """Parentheticals that carry meaning must not be treated as tags."""
        assert text_prep.clean_track_field(raw) == raw

    def test_empty_value(self):
        assert text_prep.clean_track_field("") == ""


class TestSanitizeForTTS:
    """Tests for sanitize_for_tts."""

    def test_markdown_emphasis_removed(self):
        result = text_prep.sanitize_for_tts("Un pezzo **enorme** e _storico_.")
        assert result == "Un pezzo enorme e storico."

    def test_bullet_and_numbered_lists_flattened(self):
        """Items lose their markers and gain a full stop, so they read apart."""
        raw = "- primo punto\n- secondo punto\n1. terzo punto"
        result = text_prep.sanitize_for_tts(raw)
        assert "-" not in result
        assert result == "primo punto.\nsecondo punto.\nterzo punto."

    def test_list_item_keeps_its_own_punctuation(self):
        result = text_prep.sanitize_for_tts("- primo punto!\n- secondo punto")
        assert result == "primo punto!\nsecondo punto."

    def test_horizontal_rule_is_not_read_as_a_list(self):
        assert text_prep.sanitize_for_tts("Uno.\n- - -\nDue.") == "Uno.\n\nDue."

    def test_headings_and_rules_removed(self):
        """The markers go; the rule leaves a paragraph break, i.e. a pause."""
        result = text_prep.sanitize_for_tts("## Titolo\n---\nTesto.")
        assert result == "Titolo\n\nTesto."

    def test_analysis_banner_removed(self):
        result = text_prep.sanitize_for_tts("==== LLM Analysis ====\nCiao a tutti.")
        assert result == "Ciao a tutti."

    def test_links_reduced_to_their_text(self):
        result = text_prep.sanitize_for_tts("Senti [questo pezzo](http://x.y).")
        assert result == "Senti questo pezzo."

    def test_emoji_removed(self):
        result = text_prep.sanitize_for_tts("Che disco 🔥🎵 pazzesco.")
        assert result == "Che disco pazzesco."

    def test_typographic_punctuation_normalized(self):
        result = text_prep.sanitize_for_tts("Un disco — dicono — perfetto…")
        assert result == "Un disco, dicono, perfetto..."

    def test_italian_abbreviations_expanded(self):
        result = text_prep.sanitize_for_tts("Bowie feat. Queen & Iggy, vs. tutti.")
        assert "feat." not in result
        assert "&" not in result
        assert "featuring" in result
        assert " e " in result
        assert "contro" in result

    def test_english_abbreviations_expanded(self):
        result = text_prep.sanitize_for_tts("Bowie feat. Queen & Iggy.", language="en")
        assert "featuring" in result
        assert " and " in result

    def test_percentage_expanded(self):
        assert "per cento" in text_prep.sanitize_for_tts("il 90% del pubblico")

    def test_paragraph_breaks_preserved(self):
        result = text_prep.sanitize_for_tts("Primo blocco.\n\n\n\nSecondo blocco.")
        assert result == "Primo blocco.\n\nSecondo blocco."

    def test_empty_input(self):
        assert text_prep.sanitize_for_tts("") == ""
        assert text_prep.sanitize_for_tts(None) == ""

    def test_is_idempotent(self):
        """Sanitizing twice must not change the result — both backends may call it."""
        raw = "**Ciao** — senti qui feat. Bowie \U0001f3b5\n\n- uno\n- due"
        once = text_prep.sanitize_for_tts(raw)
        assert text_prep.sanitize_for_tts(once) == once


class TestFlattenParagraphs:
    """Tests for flatten_paragraphs."""

    def test_newlines_collapsed_and_quotes_replaced(self):
        result = text_prep.flatten_paragraphs('Primo.\n\nDisse "ciao".')
        assert result == "Primo. Disse 'ciao'."


class TestTrimToWordLimit:
    """Tests for trim_to_word_limit."""

    def test_text_within_limit_untouched(self):
        text = "Una frase corta. E un'altra."
        assert text_prep.trim_to_word_limit(text, 50) == text

    def test_trims_on_sentence_boundary(self):
        text = "Prima frase qui. Seconda frase qui. Terza frase qui."
        result = text_prep.trim_to_word_limit(text, 7)
        assert result == "Prima frase qui. Seconda frase qui."

    def test_first_sentence_always_kept(self):
        text = "Una frase molto piu lunga del limite richiesto. Altra."
        result = text_prep.trim_to_word_limit(text, 3)
        assert result == "Una frase molto piu lunga del limite richiesto."

    def test_zero_limit_disables_trimming(self):
        text = "Prima. Seconda. Terza."
        assert text_prep.trim_to_word_limit(text, 0) == text


class TestLexicon:
    """Tests for the pronunciation lexicon."""

    @pytest.fixture
    def lexicon(self):
        return {
            "mode": "respell",
            "entries": {
                "Radiohead": {"respell": "Reidio Hed", "ipa": "ˈreɪdioʊhɛd"},
                "Mode": {"respell": "Mòd", "ipa": "moʊd"},
                "Depeche Mode": {"respell": "Depèsh Mòud", "ipa": "dəˈpɛʃ moʊd"},
            },
        }

    def test_respellings_applied(self, lexicon):
        result = text_prep.apply_respellings("Ora i Radiohead.", lexicon)
        assert result == "Ora i Reidio Hed."

    def test_respelling_is_case_insensitive(self, lexicon):
        assert "Reidio Hed" in text_prep.apply_respellings("i RADIOHEAD", lexicon)

    def test_longest_phrase_wins(self, lexicon):
        """'Depeche Mode' must not be chewed up by the shorter 'Mode' entry."""
        result = text_prep.apply_respellings("i Depeche Mode", lexicon)
        assert result == "i Depèsh Mòud"

    def test_partial_words_are_not_matched(self, lexicon):
        assert text_prep.apply_respellings("Modello", lexicon) == "Modello"

    def test_respellings_skipped_in_ipa_mode(self, lexicon):
        lexicon["mode"] = "ipa"
        text = "Ora i Radiohead."
        assert text_prep.apply_respellings(text, lexicon) == text

    def test_ipa_entries_only_for_phrases_present(self, lexicon):
        lexicon["mode"] = "ipa"
        entries = text_prep.ipa_entries_for("Ora i Radiohead.", lexicon)
        assert entries == [("Radiohead", "ˈreɪdioʊhɛd")]

    def test_ipa_entries_empty_in_respell_mode(self, lexicon):
        assert text_prep.ipa_entries_for("Ora i Radiohead.", lexicon) == []

    def test_off_mode_applies_nothing(self, lexicon):
        lexicon["mode"] = "off"
        text = "Ora i Radiohead."
        assert text_prep.apply_respellings(text, lexicon) == text
        assert text_prep.ipa_entries_for(text, lexicon) == []


class TestLoadLexicon:
    """Tests for load_lexicon file handling."""

    @pytest.fixture(autouse=True)
    def clear_cache(self):
        text_prep._lexicon_cache = None
        yield
        text_prep._lexicon_cache = None

    def _write(self, tmp_path, monkeypatch, payload):
        path = tmp_path / "pronunciations.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        monkeypatch.setattr(text_prep, "get_config_path", lambda name: path)
        return path

    def test_missing_file_yields_disabled_lexicon(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            text_prep, "get_config_path", lambda name: tmp_path / "nope.json"
        )
        lexicon = text_prep.load_lexicon(force_reload=True)
        assert lexicon == {"mode": "off", "language": None, "entries": {}}

    def test_language_is_carried_through(self, tmp_path, monkeypatch):
        self._write(
            tmp_path,
            monkeypatch,
            {"mode": "respell", "language": "it", "entries": {}},
        )
        assert text_prep.load_lexicon(force_reload=True)["language"] == "it"

    def test_comment_keys_are_ignored(self, tmp_path, monkeypatch):
        self._write(
            tmp_path,
            monkeypatch,
            {
                "mode": "respell",
                "entries": {
                    "_note": "ignore me",
                    "Queen": {"respell": "Cuìn"},
                },
            },
        )
        lexicon = text_prep.load_lexicon(force_reload=True)
        assert list(lexicon["entries"]) == ["Queen"]

    def test_unknown_mode_falls_back_to_respell(self, tmp_path, monkeypatch):
        self._write(tmp_path, monkeypatch, {"mode": "nonsense", "entries": {}})
        assert text_prep.load_lexicon(force_reload=True)["mode"] == "respell"

    def test_malformed_file_does_not_raise(self, tmp_path, monkeypatch):
        path = tmp_path / "pronunciations.json"
        path.write_text("{ not json", encoding="utf-8")
        monkeypatch.setattr(text_prep, "get_config_path", lambda name: path)
        assert text_prep.load_lexicon(force_reload=True)["entries"] == {}


class TestPunctuationCleanup:
    """Regressions on punctuation left behind by the other passes."""

    def test_ellipsis_item_does_not_gain_a_fourth_dot(self):
        result = text_prep.sanitize_for_tts("- e per chiudere i Queen\u2026")
        assert result == "e per chiudere i Queen..."

    def test_runs_of_dots_are_collapsed(self):
        assert text_prep.sanitize_for_tts("Aspetta.....") == "Aspetta..."


class TestLexiconLanguage:
    """A respelling is written for one language's spelling rules."""

    @pytest.fixture
    def italian_lexicon(self):
        return {
            "mode": "respell",
            "language": "it",
            "entries": {"Radiohead": {"respell": "Reidio Hed"}},
        }

    def test_applied_when_the_language_matches(self, italian_lexicon):
        result = text_prep.apply_respellings("i Radiohead", italian_lexicon, "it")
        assert result == "i Reidio Hed"

    def test_skipped_for_another_language(self, italian_lexicon):
        """An Italian respelling read by an English voice would be worse, not better."""
        result = text_prep.apply_respellings("i Radiohead", italian_lexicon, "en")
        assert result == "i Radiohead"

    def test_lexicon_without_language_applies_everywhere(self):
        lexicon = {"mode": "respell", "entries": {"Queen": {"respell": "Cuìn"}}}
        assert text_prep.apply_respellings("i Queen", lexicon, "en") == "i Cuìn"
