"""
Tests for LLM integration.
"""

import os
from unittest.mock import MagicMock, Mock, patch

import pytest
import requests

from songs_teller import llm


class TestProcessWithLLM:
    """Tests for process_with_llm function."""

    def test_process_with_llm_empty_songs(self):
        """Test processing with empty song list."""
        # Should return early without error
        llm.process_with_llm([])

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_google")
    @patch("songs_teller.llm.config")
    @patch("songs_teller.llm.os.path.exists")
    @patch("builtins.open", create=True)
    def test_process_with_llm_google_mode(
        self, mock_open, mock_exists, mock_config_module, mock_llm_google, mock_speak, sample_songs
    ):
        """Test processing songs with Google mode."""
        # Mock config as a dictionary
        config_dict = {
            "mode": "google",
            "prompt_file": "prompt.txt",
            "google": {"llm_model": "gemini-2.0-flash"},
        }
        
        # Replace the config module's dict
        mock_config_module.clear()
        mock_config_module.update(config_dict)
        mock_config_module.get = lambda key, default=None: config_dict.get(key, default)
        mock_config_module.__getitem__ = lambda key: config_dict[key]
        
        mock_exists.return_value = True
        mock_file = MagicMock()
        mock_file.read.return_value = "Analyze these songs:\n{songs_list}"
        mock_open.return_value.__enter__.return_value = mock_file

        mock_llm_google.return_value = '{"script":"Test commentary", "used_fact_ids":["F1"]}'

        llm.process_with_llm(sample_songs, play_opening_audio=True)

        mock_llm_google.assert_called_once()
        mock_speak.assert_called_once()
        assert mock_speak.call_args.args[0] == "Test commentary"
        assert mock_speak.call_args.kwargs["play_opening_audio"] is True

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_local")
    @patch("songs_teller.llm.config")
    @patch("songs_teller.llm.os.path.exists")
    @patch("builtins.open", create=True)
    def test_process_with_llm_local_mode(
        self, mock_open, mock_exists, mock_config_module, mock_llm_local, mock_speak, sample_songs
    ):
        """Test processing songs with local mode."""
        config_dict = {
            "mode": "local",
            "prompt_file": "prompt.txt",
            "local": {"llm_model": "llama3.1"},
        }
        
        mock_config_module.clear()
        mock_config_module.update(config_dict)
        mock_config_module.get = lambda key, default=None: config_dict.get(key, default)
        mock_config_module.__getitem__ = lambda key: config_dict[key]
        
        mock_exists.return_value = True
        mock_file = MagicMock()
        mock_file.read.return_value = "Analyze these songs:\n{songs_list}"
        mock_open.return_value.__enter__.return_value = mock_file

        mock_llm_local.return_value = '{"script":"Test commentary", "used_fact_ids":["F1"]}'

        llm.process_with_llm(sample_songs)

        mock_llm_local.assert_called_once()
        mock_speak.assert_called_once()
        assert mock_speak.call_args.args[0] == "Test commentary"

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_google")
    @patch("songs_teller.llm.config")
    def test_process_with_llm_no_content(self, mock_config_module, mock_llm_google, mock_speak, sample_songs):
        """Test processing when LLM returns None."""
        config_dict = {
            "mode": "google",
            "prompt_file": "prompt.txt",
            "google": {"llm_model": "gemini-2.0-flash"},
        }
        
        mock_config_module.clear()
        mock_config_module.update(config_dict)
        mock_config_module.get = lambda key, default=None: config_dict.get(key, default)
        
        mock_llm_google.return_value = None

        llm.process_with_llm(sample_songs)

        # speak_text should not be called if content is None
        mock_speak.assert_not_called()


class TestLLMGoogle:
    """Tests for _llm_google function."""

    @patch("songs_teller.llm._llm_google")
    def test_flash_default_has_reasoning_headroom(self, mock_google):
        llm._call_llm("google", llm.DEFAULT_GOOGLE_MODEL, {}, "Prompt", 500)
        mock_google.assert_called_once_with("gemini-3.8-flash", "Prompt", 800, "low")

    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_llm_google_success(self, mock_chat_class, mock_env_get):
        """Test successful Google LLM call."""
        mock_env_get.return_value = "test_api_key"
        mock_llm_instance = MagicMock()
        mock_response = MagicMock()
        mock_response.content = "Test response"
        mock_llm_instance.invoke.return_value = mock_response
        mock_chat_class.return_value = mock_llm_instance

        result = llm._llm_google("gemini-2.0-flash", "Test prompt")

        assert result == "Test response"
        mock_chat_class.assert_called_once()
        mock_llm_instance.invoke.assert_called_once_with("Test prompt")

    @patch("songs_teller.llm.os.environ.get")
    def test_llm_google_no_api_key(self, mock_env_get):
        """Test Google LLM call without API key."""
        mock_env_get.return_value = None

        result = llm._llm_google("gemini-2.0-flash", "Test prompt")

        assert result is None


class TestLLMLocal:
    """Tests for _llm_local function."""

    @patch("songs_teller.llm.requests.post")
    def test_llm_local_success(self, mock_post, mock_config):
        """Test successful local LLM call."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"response": "Test response"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        mode_config = {"llm_api_url": "http://localhost:11434", "llm_model": "llama3.1"}

        result = llm._llm_local("llama3.1", mode_config, "Test prompt")

        assert result == "Test response"
        mock_post.assert_called_once()
        call_args = mock_post.call_args
        assert call_args[1]["json"]["model"] == "llama3.1"
        assert call_args[1]["json"]["prompt"] == "Test prompt"

    @patch("songs_teller.llm.requests.post")
    def test_llm_local_url_with_api_path(self, mock_post):
        """Test local LLM call with URL containing /api/ path."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"response": "Test response"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        mode_config = {"llm_api_url": "http://localhost:11434/api/generate", "llm_model": "llama3.1"}

        result = llm._llm_local("llama3.1", mode_config, "Test prompt")

        assert result == "Test response"
        # Verify URL was cleaned
        call_url = mock_post.call_args[0][0]
        assert "/api/generate" in call_url
        assert not call_url.startswith("http://localhost:11434/api/api")

    @patch("songs_teller.llm.requests.post")
    def test_llm_local_request_error(self, mock_post):
        """Test local LLM call with request error."""
        mock_post.side_effect = requests.exceptions.RequestException("Connection error")

        mode_config = {"llm_api_url": "http://localhost:11434", "llm_model": "llama3.1"}

        # Should return None instead of raising exception
        result = llm._llm_local("llama3.1", mode_config, "Test prompt")
        assert result is None

    @patch("songs_teller.llm.requests.post")
    def test_llm_local_passes_timeout(self, mock_post):
        """Verify timeout is passed to requests.post."""
        mock_response = MagicMock()
        mock_response.json.return_value = {"response": "ok"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        mode_config = {"llm_api_url": "http://localhost:11434"}
        llm._llm_local("llama3.1", mode_config, "prompt")

        _, kwargs = mock_post.call_args
        assert "timeout" in kwargs
        assert kwargs["timeout"] == llm.HTTP_TIMEOUT


class TestForceUnloadModel:
    """Tests for force_unload_model function."""

    @patch("songs_teller.llm.requests.post")
    def test_force_unload_model_success(self, mock_post):
        """Test successfully unloading model."""
        mock_post.return_value = MagicMock()

        result = llm.force_unload_model("http://localhost:11434", "llama3.1")

        assert result is True
        mock_post.assert_called_once()
        call_args = mock_post.call_args
        assert call_args[0][0] == "http://localhost:11434/api/generate"
        assert call_args[1]["json"]["keep_alive"] == 0

    @patch("songs_teller.llm.requests.post")
    def test_force_unload_model_url_cleanup(self, mock_post):
        """Test URL cleanup in force_unload_model."""
        mock_post.return_value = MagicMock()

        llm.force_unload_model("http://localhost:11434/api/generate", "llama3.1")

        # Verify URL was cleaned
        call_url = mock_post.call_args[0][0]
        assert call_url == "http://localhost:11434/api/generate"

    @patch("songs_teller.llm.requests.post")
    def test_force_unload_model_error(self, mock_post):
        """Test unloading model with error."""
        mock_post.side_effect = Exception("Connection error")

        result = llm.force_unload_model("http://localhost:11434", "llama3.1")

        assert result is False


class TestSafePrint:
    """Tests for _safe_print."""

    def test_plain_text_printed(self, capsys):
        llm._safe_print("Ciao a tutti.")
        assert capsys.readouterr().out == "Ciao a tutti.\n"

    def test_unencodable_characters_do_not_raise(self, monkeypatch):
        """A cp1252 console must not kill the narration over an emoji."""
        printed = {}
        calls = {"n": 0}

        def fake_print(text):
            calls["n"] += 1
            if calls["n"] == 1:
                raise UnicodeEncodeError("charmap", text, 0, 1, "boom")
            printed["text"] = text

        monkeypatch.setattr("builtins.print", fake_print)
        monkeypatch.setattr(llm.sys, "stdout", MagicMock(encoding="cp1252"))

        llm._safe_print("Che disco \U0001f525")

        assert "Che disco" in printed["text"]


class TestExtractText:
    """Tests for _extract_text."""

    def test_plain_string(self):
        assert llm._extract_text("Ciao a tutti.") == "Ciao a tutti."

    def test_thinking_blocks_are_dropped(self):
        """A reasoning model's scratchpad must never reach the speaker."""
        content = [
            {"type": "thinking", "thinking": "Let me plan the answer..."},
            {"type": "text", "text": "Che viaggio tra le icone del pop."},
        ]
        assert llm._extract_text(content) == "Che viaggio tra le icone del pop."

    def test_multiple_text_blocks_joined(self):
        content = [
            {"type": "text", "text": "Prima parte."},
            {"type": "text", "text": "Seconda parte."},
        ]
        assert llm._extract_text(content) == "Prima parte. Seconda parte."

    def test_only_thinking_yields_empty(self):
        content = [{"type": "thinking", "thinking": "..."}]
        assert llm._extract_text(content) == ""

    def test_list_of_strings(self):
        assert llm._extract_text(["Uno.", "Due."]) == "Uno. Due."


class TestThinkingLevel:
    """Tests for the reasoning-effort plumbing."""

    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_thinking_level_passed_to_the_client(self, mock_chat_class, mock_env_get):
        mock_env_get.return_value = "test_api_key"
        mock_chat_class.return_value.invoke.return_value = MagicMock(
            content="Test response"
        )

        llm._llm_google("gemma-4-31b-it", "Test prompt", 500, "minimal")

        assert mock_chat_class.call_args[1]["thinking_level"] == "minimal"
        assert mock_chat_class.call_args[1]["max_output_tokens"] == 500

    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_no_thinking_level_when_none(self, mock_chat_class, mock_env_get):
        mock_env_get.return_value = "test_api_key"
        mock_chat_class.return_value.invoke.return_value = MagicMock(
            content="Test response"
        )

        llm._llm_google("gemini-2.0-flash", "Test prompt", 500, None)

        assert "thinking_level" not in mock_chat_class.call_args[1]

    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_retries_without_thinking_level_when_rejected(
        self, mock_chat_class, mock_env_get
    ):
        """Models that reject the setting must still produce a commentary."""
        mock_env_get.return_value = "test_api_key"
        ok_client = MagicMock()
        ok_client.invoke.return_value = MagicMock(content="Test response")

        failing_client = MagicMock()
        failing_client.invoke.side_effect = ValueError(
            "400 INVALID_ARGUMENT: Thinking is not supported for this model."
        )

        mock_chat_class.side_effect = [failing_client, ok_client]

        result = llm._llm_google("some-model", "Test prompt", 500, "minimal")

        assert result == "Test response"
        assert mock_chat_class.call_count == 2
        assert "thinking_level" not in mock_chat_class.call_args_list[1][1]

    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_failure_without_thinking_level_propagates(
        self, mock_chat_class, mock_env_get
    ):
        mock_env_get.return_value = "test_api_key"
        mock_chat_class.return_value.invoke.side_effect = ValueError("boom")

        with pytest.raises(ValueError):
            llm._llm_google("some-model", "Test prompt", 500, None)


class TestEmptyResponseDiagnostics:
    """The budget-exhaustion case must be explained, not swallowed."""

    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_reasoning_exhaustion_is_logged(self, mock_chat_class, mock_env_get, caplog):
        mock_env_get.return_value = "test_api_key"
        response = MagicMock()
        response.content = [{"type": "thinking", "thinking": "..."}]
        response.response_metadata = {"finish_reason": "MAX_TOKENS"}
        response.usage_metadata = {"output_token_details": {"reasoning": 497}}
        mock_chat_class.return_value.invoke.return_value = response

        with caplog.at_level("ERROR"):
            result = llm._llm_google("gemini-3.8-flash", "Test prompt", 500, "low")

        assert result == ""
        assert "gemini-3.8-flash" in caplog.text
        assert "reasoning" in caplog.text
        assert "thinking_level" in caplog.text


class TestThinkingRetryScope:
    """Reasoning settings only affect retries for unsupported parameters."""

    @pytest.mark.parametrize("message", [
        "500 INTERNAL. Internal error encountered.",
        "429 RESOURCE_EXHAUSTED. You exceeded your current quota.",
    ])
    @patch("songs_teller.llm.os.environ.get")
    @patch("songs_teller.llm.ChatGoogleGenerativeAI")
    def test_provider_errors_are_not_retried_without_thinking(
        self, mock_chat_class, mock_env_get, message
    ):
        mock_env_get.return_value = "test_api_key"
        mock_chat_class.return_value.invoke.side_effect = RuntimeError(message)

        with pytest.raises(RuntimeError):
            llm._llm_google("gemma-4-31b-it", "Test prompt", 500, "minimal")

        assert mock_chat_class.call_count == 1

    @pytest.mark.parametrize(
        "message, expected",
        [
            ("400 INVALID_ARGUMENT. Thinking budget is not supported", True),
            ("Thinking is not supported for this model", True),
            ("500 INTERNAL. Internal error encountered.", False),
            ("429 RESOURCE_EXHAUSTED", False),
            ("Connection timed out", False),
        ],
    )
    def test_error_classification(self, message, expected):
        assert llm._is_unsupported_parameter_error(Exception(message)) is expected


class TestSessionMemory:
    """The speaker must carry the night forward from one set to the next."""

    @pytest.fixture
    def store(self, tmp_path):
        """Point the module's history at a scratch file for the test."""
        from songs_teller.history import SessionHistory

        store = SessionHistory(path=tmp_path / "history.json")
        with patch("songs_teller.llm.history", store):
            yield store

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_google")
    def test_songs_and_commentary_are_remembered(
        self, mock_llm_google, mock_speak, store, sample_songs
    ):
        mock_llm_google.return_value = '{"script":"Che set.", "used_fact_ids":["F1"]}'
        mock_speak.return_value = True

        llm.process_with_llm(sample_songs)

        context = store.context().text
        assert "Che set." in context
        assert sample_songs[0]["title"] in context

    @patch("songs_teller.llm.speak_text", return_value=False)
    @patch("songs_teller.llm._llm_google")
    def test_prefilled_facts_only_enter_history_after_playback(
        self, mock_llm_google, mock_speak, store
    ):
        songs = [{"artist": "RPWL", "title": "World Through My Eyes - Revisited"}]
        mock_llm_google.return_value = (
            '{"script":"I RPWL registrarono a Nuova Delhi.", '
            '"topic":"Le sessioni in India", "used_fact_ids":["F1", "unknown"]}'
        )

        llm.process_with_llm(songs)
        prompt = mock_llm_google.call_args.args[1]
        assert "Nuova Delhi" in prompt
        assert mock_speak.call_args.args[0] == "I RPWL registrarono a Nuova Delhi."
        context = store.context()
        assert not context.aired_fact_ids
        assert "I RPWL registrarono a Nuova Delhi." not in context.text

        receipt = mock_speak.call_args.args[1]
        llm.record_playback(receipt)
        assert store.context().aired_fact_ids == {"rpwl-world-through-my-eyes-new-delhi"}

        llm.process_with_llm(songs)
        prompt = mock_llm_google.call_args.args[1]
        assert "Le sessioni in India" in prompt
        assert "F1 | RPWL" in prompt
        assert "fecero registrare strumenti indiani" not in prompt

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_google")
    def test_songs_survive_a_failed_call(
        self, mock_llm_google, mock_speak, store, sample_songs
    ):
        """The set was played even when the model had nothing to say about it."""
        mock_llm_google.side_effect = RuntimeError("boom")

        llm.process_with_llm(sample_songs)

        assert sample_songs[0]["title"] in store.context().text

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_google")
    def test_previous_set_reaches_the_prompt(
        self, mock_llm_google, mock_speak, store, sample_songs
    ):
        mock_llm_google.return_value = (
            '{"script":"Karma Police, girata in una notte.", "used_fact_ids":["F1"]}'
        )
        mock_speak.return_value = True
        llm.process_with_llm([{"artist": "Radiohead", "title": "Karma Police"}])

        llm.process_with_llm(sample_songs)

        prompt = mock_llm_google.call_args[0][1]
        assert "Radiohead - Karma Police" in prompt
        assert "Karma Police, girata in una notte." in prompt

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._llm_google")
    def test_current_set_is_not_offered_as_history(
        self, mock_llm_google, mock_speak, store, sample_songs
    ):
        """The songs on the table are not "earlier tonight"."""
        mock_llm_google.return_value = "Che set."

        llm.process_with_llm(sample_songs)

        prompt = mock_llm_google.call_args[0][1]
        assert "minuti fa" not in prompt

    @patch("songs_teller.llm.speak_text")
    @patch("songs_teller.llm._call_llm")
    def test_set_without_musical_context_skips_generation(self, mock_llm, mock_speak, store):
        song = {"artist": "Uncatalogued artist", "title": "Uncatalogued track"}

        llm.process_with_llm([song])

        mock_llm.assert_not_called()
        mock_speak.assert_not_called()
        assert song["title"] in store.context().text

    @patch("songs_teller.llm.speak_text", return_value=True)
    @patch("songs_teller.llm._call_llm", return_value='{"script":"Che set.", "used_fact_ids":[]}')
    def test_script_without_a_source_uses_the_editorial_note(self, mock_llm, mock_speak, store):
        del mock_llm
        llm.process_with_llm([{"artist": "RPWL", "title": "World Through My Eyes - Revisited"}])

        assert "Nuova Delhi" in mock_speak.call_args.args[0]
        assert store.context().aired_fact_ids == {"rpwl-world-through-my-eyes-new-delhi"}
