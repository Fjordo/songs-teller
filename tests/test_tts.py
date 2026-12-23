"""
Tests for Text-to-Speech integration.
"""

import array
import io
import os
import tempfile
import wave
from unittest.mock import MagicMock, Mock, patch

import pytest

from songs_teller import tts


class TestSpeakText:
    """Tests for speak_text function."""

    @patch("songs_teller.tts.config")
    def test_speak_text_disabled(self, mock_config):
        """Test speak_text when audio is disabled."""
        mock_config.get.side_effect = lambda key, default=False: {
            "play_audio": False,
        }.get(key, default)

        # Should return early without error
        tts.speak_text("Test text")

    @patch("songs_teller.tts.play_and_delete")
    @patch("songs_teller.tts._synthesize_audio")
    @patch("songs_teller.tts.config")
    def test_speak_text_google_mode_immediate(
        self, mock_config, mock_synthesize, mock_play
    ):
        """Test speak_text in Google mode with immediate playback."""
        mock_config.get.side_effect = lambda key, default=False: {
            "play_audio": True,
            "buffer_audio": False,
            "mode": "google",
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "google": {
                "tts_options": {"response_format": "wav"},
            },
        }[key]

        mock_synthesize.return_value = True

        tts.speak_text("Test text")

        mock_synthesize.assert_called_once()
        mock_play.assert_called_once()

    @patch("songs_teller.tts.synthesize_audio_google")
    @patch("songs_teller.tts.config")
    def test_speak_text_google_mode_buffered(
        self, mock_config, mock_synthesize, tmp_path, monkeypatch
    ):
        """Test speak_text in Google mode with buffering."""
        mock_config.get.side_effect = lambda key, default=False: {
            "play_audio": True,
            "buffer_audio": True,
            "mode": "google",
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "google": {
                "tts_options": {"response_format": "wav"},
            },
        }[key]

        mock_synthesize.return_value = True
        monkeypatch.setattr(tts, "get_project_root", lambda: tmp_path)
        monkeypatch.setattr(tts, "_buffer_receipts", {})

        receipt = {"entry_id": "test", "commentary": "Test text", "topic": "", "fact_ids": []}
        with patch("songs_teller.tts.play_and_delete") as mock_play:
            assert not tts.speak_text("Test text", receipt, play_opening_audio=True)
        mock_play.assert_not_called()
        # A restarted process can recover the receipt with the exact buffered audio.
        tts._buffer_receipts.clear()
        filename, recovered = tts.take_buffered_audio()
        assert os.path.isfile(filename)
        assert recovered == receipt
        assert tts.take_buffered_audio() is None

        mock_synthesize.assert_called_once()

    @patch("songs_teller.tts.play_and_delete")
    @patch("songs_teller.tts._synthesize_audio")
    @patch("songs_teller.tts.config")
    def test_speak_text_local_mode(
        self, mock_config, mock_synthesize, mock_play
    ):
        """Test speak_text in local mode."""
        mock_config.get.side_effect = lambda key, default=False: {
            "play_audio": True,
            "buffer_audio": False,
            "mode": "local",
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "local": {
                "tts_options": {"response_format": "mp3"},
            },
        }[key]

        mock_synthesize.return_value = True

        tts.speak_text("Test text")

        mock_synthesize.assert_called_once()
        mock_play.assert_called_once()


class TestSynthesizeAudioGoogle:
    """Tests for synthesize_audio_google function."""

    @patch("songs_teller.tts.service_account.Credentials.from_service_account_file")
    @patch("songs_teller.tts.texttospeech.TextToSpeechClient")
    @patch("songs_teller.tts._synthesize_chunks")
    @patch("songs_teller.tts.get_config_path")
    @patch("songs_teller.tts.config")
    def test_synthesize_audio_google_success(
        self, mock_config, mock_get_path, mock_synthesize_chunks, mock_client_class, mock_credentials
    ):
        """Test successful Google TTS synthesis."""
        from pathlib import Path
        
        mock_config.get.side_effect = lambda key, default=None: {
            "google": {
                "tts_voice": "en-US-Neural2-D",
                "tts_language_code": "en-US",
                "tts_key_path": "test_key.json",
            },
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "google": {
                "tts_voice": "en-US-Neural2-D",
                "tts_language_code": "en-US",
                "tts_key_path": "test_key.json",
            },
        }[key]

        from unittest.mock import MagicMock
        mock_key_path = MagicMock(spec=Path)
        mock_key_path.exists.return_value = True
        mock_get_path.return_value = mock_key_path

        mock_client = MagicMock()
        mock_client_class.return_value = mock_client

        mock_synthesize_chunks.return_value = [b"fake audio data"]

        with tempfile.NamedTemporaryFile(delete=False) as f:
            temp_path = f.name

        try:
            result = tts.synthesize_audio_google("Test text", temp_path)
            assert result is True
            assert os.path.exists(temp_path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    @patch("songs_teller.tts.config")
    def test_synthesize_audio_google_no_key_path(self, mock_config):
        """Test Google TTS synthesis without key path."""
        mock_config.get.side_effect = lambda key, default=None: {
            "google": {
                "tts_key_path": None,
            },
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "google": {
                "tts_key_path": None,
            },
        }[key]

        result = tts.synthesize_audio_google("Test text", "output.wav")
        assert result is False

    @patch("songs_teller.tts.service_account.Credentials.from_service_account_file")
    @patch("songs_teller.tts.config")
    def test_synthesize_audio_google_exception(self, mock_config, mock_credentials):
        """Test Google TTS synthesis with exception."""
        mock_config.get.side_effect = lambda key, default=None: {
            "google": {
                "tts_voice": "en-US-Neural2-D",
                "tts_language_code": "en-US",
                "tts_key_path": "test_key.json",
            },
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "google": {
                "tts_voice": "en-US-Neural2-D",
                "tts_language_code": "en-US",
                "tts_key_path": "test_key.json",
            },
        }[key]

        mock_credentials.side_effect = Exception("Invalid credentials")

        result = tts.synthesize_audio_google("Test text", "output.wav")
        assert result is False


class TestSynthesizeAudioLocal:
    """Tests for synthesize_audio_local function."""

    @patch("songs_teller.tts.requests.post")
    @patch("songs_teller.tts.config")
    def test_synthesize_audio_local_success(self, mock_config, mock_post):
        """Test successful local TTS synthesis."""
        mock_config.get.side_effect = lambda key, default=None: {
            "local": {
                "tts_api_url": "http://localhost:5500/v1/audio/speech",
                "tts_voice": "alloy",
                "tts_options": {
                    "response_format": "mp3",
                    "speed": 1.0,
                },
            },
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "local": {
                "tts_api_url": "http://localhost:5500/v1/audio/speech",
                "tts_voice": "alloy",
                "tts_options": {
                    "response_format": "mp3",
                    "speed": 1.0,
                },
            },
        }[key]

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.iter_content.return_value = [b"fake audio data"]
        mock_post.return_value = mock_response

        with tempfile.NamedTemporaryFile(delete=False) as f:
            temp_path = f.name

        try:
            result = tts.synthesize_audio_local("Test text", temp_path)
            assert result is True
            mock_post.assert_called_once()
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    @patch("songs_teller.tts.requests.post")
    @patch("songs_teller.tts.config")
    def test_synthesize_audio_local_passes_timeout(self, mock_config, mock_post):
        """Verify timeout is forwarded to requests.post."""
        mock_config.get.side_effect = lambda key, default=None: {
            "local": {
                "tts_api_url": "http://localhost:5500/v1/audio/speech",
                "tts_voice": "alloy",
                "tts_options": {"response_format": "mp3"},
            },
        }.get(key, default)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.iter_content.return_value = [b"audio"]
        mock_post.return_value = mock_response

        with tempfile.NamedTemporaryFile(delete=False) as f:
            path = f.name
        try:
            tts.synthesize_audio_local("hello", path)
            _, kwargs = mock_post.call_args
            assert "timeout" in kwargs
            assert kwargs["timeout"] == tts.HTTP_TIMEOUT
        finally:
            if os.path.exists(path):
                os.remove(path)

    @patch("songs_teller.tts.config")
    def test_synthesize_audio_local_no_url(self, mock_config):
        """Test local TTS synthesis without URL."""
        mock_config.get.side_effect = lambda key, default=None: {
            "local": {
                "tts_api_url": None,
            },
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "local": {
                "tts_api_url": None,
            },
        }[key]

        result = tts.synthesize_audio_local("Test text", "output.mp3")
        assert result is False

    @patch("songs_teller.tts.requests.post")
    @patch("songs_teller.tts.config")
    def test_synthesize_audio_local_long_text(self, mock_config, mock_post):
        """Test local TTS synthesis with long text (uses /long endpoint)."""
        long_text = "x" * 3000  # Longer than 3000 chars

        mock_config.get.side_effect = lambda key, default=None: {
            "local": {
                "tts_api_url": "http://localhost:5500/v1/audio/speech",
                "tts_voice": "alloy",
                "tts_options": {"response_format": "mp3"},
            },
        }.get(key, default)

        mock_config.__getitem__ = lambda self, key: {
            "local": {
                "tts_api_url": "http://localhost:5500/v1/audio/speech",
                "tts_voice": "alloy",
                "tts_options": {"response_format": "mp3"},
            },
        }[key]

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.iter_content.return_value = [b"fake audio data"]
        mock_post.return_value = mock_response

        with tempfile.NamedTemporaryFile(delete=False) as f:
            temp_path = f.name

        try:
            tts.synthesize_audio_local(long_text, temp_path)
            # Verify URL was modified to include /long
            call_url = mock_post.call_args[0][0]
            assert "/long" in call_url
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)


class TestConcatenateAudioParts:
    """Tests for _concatenate_audio_parts function."""

    def _make_wav_bytes(self, num_frames: int = 100) -> bytes:
        """Create minimal valid WAV bytes for testing."""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"\x00\x00" * num_frames)
        return buf.getvalue()

    def test_single_chunk_written_as_is(self, tmp_path):
        """A single audio part is written directly without WAV processing."""
        data = b"raw audio bytes"
        output = str(tmp_path / "out.wav")
        tts._concatenate_audio_parts([data], output)
        with open(output, "rb") as f:
            assert f.read() == data

    def test_multiple_wav_chunks_produce_valid_wav(self, tmp_path):
        """Multiple WAV chunks are merged into a single valid WAV file."""
        chunk1 = self._make_wav_bytes(50)
        chunk2 = self._make_wav_bytes(75)
        output = str(tmp_path / "merged.wav")

        tts._concatenate_audio_parts([chunk1, chunk2], output, silence_ms=0)

        with wave.open(output, "rb") as w:
            assert w.getnframes() == 125  # 50 + 75

    def test_silence_inserted_between_chunks(self, tmp_path):
        """A short silence separates merged chunks so the seam is not a cut."""
        chunk1 = self._make_wav_bytes(50)
        chunk2 = self._make_wav_bytes(75)
        output = str(tmp_path / "merged.wav")

        tts._concatenate_audio_parts([chunk1, chunk2], output, silence_ms=100)

        silence_frames = int(22050 * 100 / 1000)
        with wave.open(output, "rb") as w:
            assert w.getnframes() == 125 + silence_frames

    def test_silence_only_between_chunks_not_at_the_end(self, tmp_path):
        """Three chunks get two silences, not three."""
        chunks = [self._make_wav_bytes(10) for _ in range(3)]
        output = str(tmp_path / "merged.wav")

        tts._concatenate_audio_parts(chunks, output, silence_ms=100)

        silence_frames = int(22050 * 100 / 1000)
        with wave.open(output, "rb") as w:
            assert w.getnframes() == 30 + 2 * silence_frames

    def test_multiple_chunks_fallback_on_invalid_wav(self, tmp_path):
        """Falls back to raw concatenation when chunks are not valid WAV."""
        chunk1 = b"not a wav header part1"
        chunk2 = b"not a wav header part2"
        output = str(tmp_path / "out.bin")

        tts._concatenate_audio_parts([chunk1, chunk2], output)

        with open(output, "rb") as f:
            assert f.read() == chunk1 + chunk2


class TestSplitTextForTTS:
    """Tests for _split_text_for_tts function."""

    def test_split_text_short(self):
        """Test splitting short text (should not split)."""
        text = "This is a short text."
        chunks = tts._split_text_for_tts(text, 1000)
        assert len(chunks) == 1
        assert chunks[0] == text

    def test_split_text_long(self):
        """Test splitting long text."""
        # Create text longer than max_bytes
        text = "This is a sentence. " * 100
        chunks = tts._split_text_for_tts(text, 100)
        assert len(chunks) > 1
        # Verify all chunks are within limit
        for chunk in chunks:
            assert len(chunk.encode("utf-8")) <= 100

    def test_split_text_sentence_boundaries(self):
        """Test that splitting respects sentence boundaries."""
        text = "First sentence. Second sentence. Third sentence."
        chunks = tts._split_text_for_tts(text, 20)
        # Should split on sentence boundaries when possible
        assert len(chunks) >= 1


class TestPlayAndDelete:
    """Tests for play_and_delete function."""

    @pytest.fixture(autouse=True)
    def reset_mixer_flag(self):
        """Reset the lazy-init flag so each test starts fresh."""
        import songs_teller.tts as tts_mod
        original = tts_mod._mixer_initialized
        tts_mod._mixer_initialized = False
        yield
        tts_mod._mixer_initialized = original

    @patch("songs_teller.tts.pygame.mixer")
    def test_play_and_delete_success(self, mock_mixer):
        """Test successful audio playback and deletion."""
        mock_mixer.init = MagicMock()
        mock_mixer.music = MagicMock()
        mock_mixer.music.get_busy.return_value = False

        with tempfile.NamedTemporaryFile(delete=False) as f:
            temp_path = f.name
            f.write(b"fake audio")

        try:
            tts.play_and_delete(temp_path)
            mock_mixer.init.assert_called_once()
            mock_mixer.music.load.assert_called_once_with(temp_path)
            mock_mixer.music.play.assert_called_once()
            # quit() is no longer called — mixer stays alive across calls
            mock_mixer.quit.assert_not_called()
            assert not os.path.exists(temp_path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    @pytest.mark.parametrize("opening", ["present", "missing", "unplayable"])
    @pytest.mark.parametrize("synthesized", [True, False])
    def test_opening_plays_only_after_successful_synthesis(
        self, tmp_path, monkeypatch, opening, synthesized
    ):
        intro = tmp_path / "opening.mp3"
        if opening != "missing":
            intro.touch()
        monkeypatch.setattr(tts, "get_project_root", lambda: tmp_path)
        monkeypatch.setattr(tts, "config", {
            "play_audio": True,
            "opening_audio_path": intro.name,
        })
        events = []

        def synthesize(text, filename, mode):
            events.append("synthesis")
            return synthesized

        def play(filename):
            assert tts._playback_lock.locked()
            if filename == str(intro):
                events.append("opening")
                if opening == "unplayable":
                    raise RuntimeError("Bad audio")
            else:
                events.append("commentary")

        monkeypatch.setattr(tts, "_synthesize_audio", synthesize)
        monkeypatch.setattr(tts, "_play_audio_file_locked", play)

        assert tts.speak_text("Test text", play_opening_audio=True) is synthesized
        expected = ["synthesis"]
        if synthesized:
            if opening != "missing":
                expected.append("opening")
            expected.append("commentary")
        assert events == expected
        assert intro.is_file() == (opening != "missing")

    @patch("songs_teller.tts.pygame.mixer")
    def test_mixer_initialized_only_once(self, mock_mixer):
        """_ensure_mixer should call init exactly once across multiple plays."""
        mock_mixer.init = MagicMock()
        mock_mixer.music = MagicMock()
        mock_mixer.music.get_busy.return_value = False

        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as f:
            path = f.name
            f.write(b"audio")

        try:
            tts._ensure_mixer()
            tts._ensure_mixer()
            mock_mixer.init.assert_called_once()
        finally:
            if os.path.exists(path):
                os.remove(path)

    @patch("songs_teller.tts.pygame.mixer")
    def test_play_and_delete_import_error(self, mock_mixer):
        """Test play_and_delete when pygame is not available."""
        mock_mixer.init.side_effect = ImportError("pygame not installed")

        with tempfile.NamedTemporaryFile(delete=False) as f:
            temp_path = f.name

        try:
            tts.play_and_delete(temp_path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)


class TestVoiceControls:
    """Tests for the Google voice/audio configuration."""

    @pytest.mark.parametrize(
        "voice_name, expected",
        [
            ("it-IT-Chirp3-HD-Charon", True),
            ("en-US-Chirp3-HD-Kore", True),
            ("it-IT-Neural2-A", False),
            ("", False),
            (None, False),
        ],
    )
    def test_chirp3_detection(self, voice_name, expected):
        assert tts._is_chirp3(voice_name) is expected

    def test_speaking_rate_forwarded(self):
        cfg = tts._build_google_audio_config({"speaking_rate": 1.15}, "it-IT-Neural2-A")
        assert cfg.speaking_rate == pytest.approx(1.15)

    def test_unset_options_are_left_at_native_defaults(self):
        cfg = tts._build_google_audio_config({}, "it-IT-Neural2-A")
        assert cfg.speaking_rate == 0.0
        assert cfg.pitch == 0.0

    def test_pitch_kept_for_classic_voices(self):
        cfg = tts._build_google_audio_config({"pitch": -2.0}, "it-IT-Neural2-A")
        assert cfg.pitch == pytest.approx(-2.0)

    def test_pitch_dropped_for_chirp3(self):
        """Chirp 3 HD rejects pitch, so it must never reach the request."""
        cfg = tts._build_google_audio_config({"pitch": -2.0}, "it-IT-Chirp3-HD-Charon")
        assert cfg.pitch == 0.0

    def test_effects_profile_forwarded(self):
        cfg = tts._build_google_audio_config(
            {"effects_profile_id": ["headphone-class-device"]}, "it-IT-Neural2-A"
        )
        assert list(cfg.effects_profile_id) == ["headphone-class-device"]


class TestSynthesisInput:
    """Tests for _build_synthesis_input."""

    def test_classic_voice_gets_plain_text(self):
        result = tts._build_synthesis_input("Ciao.", "it-IT-Neural2-A", None, True)
        assert result.text == "Ciao."
        assert not result.markup

    def test_chirp3_gets_markup_with_pauses(self):
        result = tts._build_synthesis_input(
            "Primo blocco.\n\nSecondo blocco.", "it-IT-Chirp3-HD-Charon", None, True
        )
        assert result.markup == "Primo blocco. [pause] Secondo blocco."
        assert not result.text

    def test_markup_disabled_falls_back_to_text(self):
        result = tts._build_synthesis_input(
            "Primo.\n\nSecondo.", "it-IT-Chirp3-HD-Charon", None, False
        )
        assert result.text == "Primo.\n\nSecondo."
        assert not result.markup

    def test_pronunciations_attached(self):
        pronunciations = tts.texttospeech.CustomPronunciations(
            pronunciations=[
                tts.texttospeech.CustomPronunciationParams(
                    phrase="Radiohead",
                    phonetic_encoding=(
                        tts.texttospeech.CustomPronunciationParams.PhoneticEncoding.PHONETIC_ENCODING_IPA
                    ),
                    pronunciation="ˈreɪdioʊhɛd",
                )
            ]
        )
        result = tts._build_synthesis_input(
            "Radiohead.", "it-IT-Neural2-A", pronunciations, False
        )
        assert result.custom_pronunciations.pronunciations[0].phrase == "Radiohead"


class TestSynthesizeChunksFallback:
    """Tests for the plain-text fallback in _synthesize_chunks."""

    def _client(self, failures):
        """A client that raises for the first `failures` calls, then succeeds."""
        client = MagicMock()
        calls = {"n": 0}

        def synthesize_speech(**kwargs):
            calls["n"] += 1
            if calls["n"] <= failures:
                raise ValueError("Voice does not support this input")
            response = MagicMock()
            response.audio_content = b"audio"
            return response

        client.synthesize_speech.side_effect = synthesize_speech
        return client

    def test_retries_as_plain_text_after_rejection(self):
        client = self._client(failures=1)
        parts = tts._synthesize_chunks(
            client, ["Ciao."], None, None, "it-IT-Chirp3-HD-Charon", None
        )

        assert parts == [b"audio"]
        assert client.synthesize_speech.call_count == 2
        retry_input = client.synthesize_speech.call_args[1]["input"]
        assert retry_input.text == "Ciao."
        assert not retry_input.markup

    def test_fallback_applies_to_the_remaining_chunks(self):
        """Once downgraded, later chunks go out as plain text without retrying."""
        client = self._client(failures=1)
        tts._synthesize_chunks(
            client, ["Uno.", "Due.", "Tre."], None, None, "it-IT-Chirp3-HD-Charon", None
        )

        # 2 calls for the first chunk (fail + retry), then 1 each.
        assert client.synthesize_speech.call_count == 4

    def test_second_failure_propagates(self):
        """A failure with nothing left to downgrade is a real error."""
        client = self._client(failures=2)
        with pytest.raises(ValueError):
            tts._synthesize_chunks(
                client, ["Ciao."], None, None, "it-IT-Chirp3-HD-Charon", None
            )


class TestPrepareTextForSpeech:
    """Tests for prepare_text_for_speech."""

    @patch("songs_teller.tts.apply_respellings")
    @patch("songs_teller.tts.get_language")
    def test_sanitizes_then_respells_in_the_active_language(
        self, mock_get_language, mock_respell
    ):
        mock_get_language.return_value = "it"
        mock_respell.side_effect = lambda text, language=None: text

        result = tts.prepare_text_for_speech("Un pezzo **enorme** feat. Bowie.")

        assert result == "Un pezzo enorme featuring Bowie."
        assert mock_respell.call_args[1]["language"] == "it"


class TestAudioEncoding:
    """Tests for _resolve_audio_encoding."""

    @pytest.mark.parametrize(
        "response_format, expected",
        [
            ("wav", "LINEAR16"),
            ("WAV", "LINEAR16"),
            ("linear16", "LINEAR16"),
            ("mp3", "MP3"),
            ("ogg", "OGG_OPUS"),
            (None, "LINEAR16"),
            ("flac", "LINEAR16"),
        ],
    )
    def test_format_maps_to_encoding(self, response_format, expected):
        encoding = tts._resolve_audio_encoding(response_format)
        assert encoding.name == expected

    def test_audio_config_honours_the_format(self):
        """A .mp3 file must actually contain MP3, not WAV bytes."""
        cfg = tts._build_google_audio_config(
            {"response_format": "mp3"}, "it-IT-Chirp3-HD-Charon"
        )
        assert cfg.audio_encoding.name == "MP3"


class TestNormalizeWavPeak:
    """pygame non puo' amplificare: l'unico posto e' nei campioni."""

    @staticmethod
    def _write_wav(path, samples, sampwidth=2, framerate=24000):
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(sampwidth)
            wav.setframerate(framerate)
            wav.writeframes(array.array("h", samples).tobytes())

    @staticmethod
    def _peak(path):
        with wave.open(str(path), "rb") as wav:
            data = array.array("h")
            data.frombytes(wav.readframes(wav.getnframes()))
        return max(max(data), -min(data))

    def test_a_quiet_take_is_lifted_to_the_target(self, tmp_path):
        path = tmp_path / "quiet.wav"
        self._write_wav(path, [1000, -800, 500, 0])

        assert tts.normalize_wav_peak(str(path), -1.0) is True

        target = tts.FULL_SCALE_16BIT * (10 ** (-1.0 / 20))
        assert self._peak(path) == pytest.approx(target, rel=0.01)

    def test_the_shape_of_the_waveform_survives(self, tmp_path):
        """Normalizzare e' un fattore unico su tutti i campioni, non per campione."""
        path = tmp_path / "shape.wav"
        self._write_wav(path, [1000, -500, 250])

        tts.normalize_wav_peak(str(path), -1.0)

        with wave.open(str(path), "rb") as wav:
            data = array.array("h")
            data.frombytes(wav.readframes(wav.getnframes()))
        assert data[0] / data[1] == pytest.approx(-2.0, rel=0.01)
        assert data[0] / data[2] == pytest.approx(4.0, rel=0.01)

    def test_the_format_is_preserved(self, tmp_path):
        path = tmp_path / "format.wav"
        self._write_wav(path, [1000, -800], framerate=16000)

        tts.normalize_wav_peak(str(path), -1.0)

        with wave.open(str(path), "rb") as wav:
            assert wav.getframerate() == 16000
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2

    def test_an_already_loud_take_is_left_alone(self, tmp_path):
        path = tmp_path / "loud.wav"
        self._write_wav(path, [32000, -32700])
        before = path.read_bytes()

        assert tts.normalize_wav_peak(str(path), -1.0) is False
        assert path.read_bytes() == before

    def test_silence_does_not_divide_by_zero(self, tmp_path):
        path = tmp_path / "silence.wav"
        self._write_wav(path, [0, 0, 0])

        assert tts.normalize_wav_peak(str(path), -1.0) is False

    def test_a_file_that_is_not_wav_is_refused(self, tmp_path):
        path = tmp_path / "not.wav"
        path.write_bytes(b"ID3 questo e' un mp3")

        assert tts.normalize_wav_peak(str(path), -1.0) is False

    def test_only_16_bit_is_handled(self, tmp_path):
        path = tmp_path / "eight.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(1)
            wav.setframerate(24000)
            wav.writeframes(bytes([100, 200, 50]))

        assert tts.normalize_wav_peak(str(path), -1.0) is False


class TestConfiguredLoudness:
    """Il knob assente vuol dire 'lascia il livello com'e''."""

    def test_nothing_happens_without_the_key(self, tmp_path):
        path = tmp_path / "audio.wav"
        path.write_bytes(b"non verra' nemmeno aperto")

        with patch.dict(tts.config, {}, clear=True):
            with patch.object(tts, "normalize_wav_peak") as normalize:
                tts._apply_configured_loudness(str(path))

        normalize.assert_not_called()

    def test_the_configured_peak_reaches_the_normalizer(self, tmp_path):
        path = tmp_path / "audio.wav"

        with patch.dict(tts.config, {"normalize_peak_dbfs": -3.0}):
            with patch.object(tts, "normalize_wav_peak") as normalize:
                tts._apply_configured_loudness(str(path))

        normalize.assert_called_once_with(str(path), -3.0)

    def test_a_non_wav_file_is_skipped(self, tmp_path):
        path = tmp_path / "audio.mp3"

        with patch.dict(tts.config, {"normalize_peak_dbfs": -1.0}):
            with patch.object(tts, "normalize_wav_peak") as normalize:
                tts._apply_configured_loudness(str(path))

        normalize.assert_not_called()

    def test_a_failure_does_not_cost_the_commentary(self, tmp_path):
        """Un file al livello sbagliato si sente comunque."""
        path = tmp_path / "audio.wav"

        with patch.dict(tts.config, {"normalize_peak_dbfs": -1.0}):
            with patch.object(
                tts, "normalize_wav_peak", side_effect=OSError("disco pieno")
            ):
                tts._apply_configured_loudness(str(path))  # non deve sollevare
