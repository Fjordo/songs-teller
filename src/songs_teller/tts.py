"""
Text-to-Speech synthesis and audio playback.
"""

import array
import io
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
import wave
from pathlib import Path
from threading import Lock
from typing import Dict, List, Optional, Tuple
from uuid import uuid4

logger = logging.getLogger(__name__)

import pygame
import requests
from google.cloud import texttospeech
from google.oauth2 import service_account

from songs_teller.config import config
from songs_teller.history import is_persisted
from songs_teller.language import get_language, resolve_google_voice
from songs_teller.text_prep import (
    apply_respellings,
    flatten_paragraphs,
    ipa_entries_for,
    sanitize_for_tts,
)
from songs_teller.utils import get_config_path, get_project_root

# Constants
DEFAULT_MODE = "google"
_mixer_initialized = False  # pygame mixer lifecycle — init once, never quit mid-session
_playback_lock = Lock()
_buffer_lock = Lock()
_buffer_receipts: Dict[str, Dict] = {}
GOOGLE_TTS_MAX_BYTES = 4500  # Leave margin below 5000 byte limit
LOCAL_TTS_LONG_TEXT_THRESHOLD = 3000
AUDIO_POLL_INTERVAL = 0.1  # seconds
HTTP_TIMEOUT = 240  # seconds — max wait for TTS server response
# Chunk boundaries reset the engine's prosody; a short silence turns the seam
# into something that reads as a breath instead of a glitch.
SILENCE_BETWEEN_CHUNKS_MS = 120
# Chirp 3 HD voices take a `markup` field with context-aware [pause] tags and
# ignore SSML entirely.
CHIRP3_MARKER = "chirp3-hd"


def prepare_text_for_speech(text: str) -> str:
    """
    Clean LLM prose and apply the pronunciation lexicon before synthesis.

    Args:
        text: Raw text from the LLM

    Returns:
        Text ready to hand to a speech engine
    """
    language = get_language()
    return apply_respellings(sanitize_for_tts(text, language), language=language)


def speak_text(
    text: str, receipt: Optional[Dict] = None, *, play_opening_audio: bool = False
) -> bool:
    """Synthesize the script and report whether it finished playing now."""
    if not config.get("play_audio", False):
        return False
    mode, ext = _audio_format()
    should_buffer = config.get("buffer_audio", False)
    directory = get_project_root() if should_buffer else None
    fd, filename = tempfile.mkstemp(prefix="buffered_commentary.", suffix=f".{ext}", dir=directory)
    os.close(fd)
    try:
        if not _synthesize_audio(text, filename, mode):
            return False
        if not should_buffer:
            return play_and_delete(filename, play_opening_audio=play_opening_audio)
        _publish_buffer(Path(filename), ext, receipt)
        return False
    finally:
        Path(filename).unlink(missing_ok=True)


def _audio_format() -> Tuple[str, str]:
    mode = config.get("mode", DEFAULT_MODE)
    options = config.get(mode, {}).get("tts_options", {})
    return mode, options.get("response_format", "wav")


def _publish_buffer(audio: Path, ext: str, receipt: Optional[Dict]) -> None:
    target = get_project_root() / f"buffered_commentary.{ext}"
    metadata = target.with_suffix(f".{ext}.json")
    with _buffer_lock:
        # A stale receipt must never follow replacement audio.
        metadata.unlink(missing_ok=True)
        _buffer_receipts.pop(ext, None)
        audio.replace(target)
        if receipt:
            _buffer_receipts[ext] = receipt
            if is_persisted():
                temporary = metadata.with_suffix(".json.tmp")
                temporary.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
                temporary.replace(metadata)
    logger.info("Audio buffered to %s", target)


def take_buffered_audio() -> Optional[Tuple[str, Dict]]:
    """Claim the previous audio and its receipt before starting a new script."""
    if not config.get("buffer_audio", False) or not config.get("play_audio", False):
        return None
    _, ext = _audio_format()
    root = get_project_root()
    audio = root / f"buffered_commentary.{ext}"
    metadata = audio.with_suffix(f".{ext}.json")
    with _buffer_lock:
        if not audio.is_file():
            return None
        playing = root / f"playing_commentary.{uuid4().hex}.{ext}"
        audio.replace(playing)
        receipt = _buffer_receipts.pop(ext, {})
        try:
            if metadata.is_file():
                data = json.loads(metadata.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    receipt = data
                metadata.unlink()
        except (OSError, ValueError) as error:
            logger.warning("Could not read buffered commentary receipt: %s", error)
    return str(playing), receipt


def _synthesize_audio(text: str, output_path: str, mode: str) -> bool:
    """Synthesize audio using the appropriate backend."""
    if mode == "google":
        return synthesize_audio_google(text, output_path)
    return synthesize_audio_local(text, output_path)


# ---------------------------------------------------------------------------
# Google Cloud TTS
# ---------------------------------------------------------------------------


def synthesize_audio_google(text: str, output_path: str) -> bool:
    """
    Synthesize speech using Google Cloud Text-to-Speech API.
    Handles texts longer than 5000 bytes by chunking.

    Args:
        text: Text to synthesize
        output_path: Path to save the audio file

    Returns:
        True if successful, False otherwise
    """
    try:
        google_config = config.get("google", {})
        voice_name, language_code = resolve_google_voice(google_config)
        tts_key_path = google_config.get("tts_key_path")
        tts_options = google_config.get("tts_options", {})

        if not tts_key_path:
            logger.error("google.tts_key_path not set in config.json.")
            return False

        key_path = get_config_path(tts_key_path)
        if not key_path.exists():
            logger.error("Key file not found at %s", key_path)
            return False

        logger.info("Synthesizing with Google Cloud TTS (Voice: %s)...", voice_name)

        credentials = service_account.Credentials.from_service_account_file(
            str(key_path)
        )
        client = texttospeech.TextToSpeechClient(credentials=credentials)

        voice = texttospeech.VoiceSelectionParams(
            language_code=language_code,
            name=voice_name,
        )
        audio_config = _build_google_audio_config(tts_options, voice_name)

        text = prepare_text_for_speech(text)
        pronunciations = _build_custom_pronunciations(text)

        chunks = _split_text_for_tts(text, GOOGLE_TTS_MAX_BYTES)
        audio_parts = _synthesize_chunks(
            client, chunks, voice, audio_config, voice_name, pronunciations
        )

        _concatenate_audio_parts(audio_parts, output_path)
        _apply_configured_loudness(output_path)

        logger.info("Audio saved to %s", output_path)
        return True

    except Exception as e:
        logger.error("Error in Google Cloud TTS: %s", e)
        return False


def _is_chirp3(voice_name: str) -> bool:
    """True for Chirp 3 HD voices, which take markup instead of SSML."""
    return CHIRP3_MARKER in (voice_name or "").lower()


def _resolve_audio_encoding(response_format: str):
    """Map the configured response_format to a Google audio encoding."""
    encodings = {
        "wav": texttospeech.AudioEncoding.LINEAR16,
        "linear16": texttospeech.AudioEncoding.LINEAR16,
        "mp3": texttospeech.AudioEncoding.MP3,
        "ogg": texttospeech.AudioEncoding.OGG_OPUS,
        "opus": texttospeech.AudioEncoding.OGG_OPUS,
    }
    key = (response_format or "wav").lower()
    if key not in encodings:
        logger.warning(
            "Unknown response_format %r — falling back to wav. Supported: %s.",
            response_format,
            ", ".join(sorted(encodings)),
        )
    return encodings.get(key, texttospeech.AudioEncoding.LINEAR16)


def _build_google_audio_config(tts_options: dict, voice_name: str):
    """
    Build the AudioConfig, forwarding only the options that were configured.

    Leaving a field unset lets the voice use its own native default, which is
    what we want for anything the user has not deliberately tuned.
    """
    kwargs = {
        "audio_encoding": _resolve_audio_encoding(tts_options.get("response_format"))
    }

    speaking_rate = tts_options.get("speaking_rate")
    if speaking_rate:
        kwargs["speaking_rate"] = float(speaking_rate)

    volume_gain_db = tts_options.get("volume_gain_db")
    if volume_gain_db:
        kwargs["volume_gain_db"] = float(volume_gain_db)

    sample_rate_hertz = tts_options.get("sample_rate_hertz")
    if sample_rate_hertz:
        kwargs["sample_rate_hertz"] = int(sample_rate_hertz)

    effects_profile_id = tts_options.get("effects_profile_id")
    if effects_profile_id:
        kwargs["effects_profile_id"] = list(effects_profile_id)

    pitch = tts_options.get("pitch")
    if pitch:
        if _is_chirp3(voice_name):
            logger.warning("Chirp 3 HD voices do not support 'pitch' — ignoring it.")
        else:
            kwargs["pitch"] = float(pitch)

    return texttospeech.AudioConfig(**kwargs)


def _build_custom_pronunciations(text: str):
    """Build the CustomPronunciations for the lexicon phrases present in text."""
    entries = ipa_entries_for(text)
    if not entries:
        return None

    encoding = texttospeech.CustomPronunciationParams.PhoneticEncoding
    logger.info("Applying %d custom pronunciation(s).", len(entries))
    return texttospeech.CustomPronunciations(
        pronunciations=[
            texttospeech.CustomPronunciationParams(
                phrase=phrase,
                phonetic_encoding=encoding.PHONETIC_ENCODING_IPA,
                pronunciation=ipa,
            )
            for phrase, ipa in entries
        ]
    )


def _build_synthesis_input(chunk: str, voice_name: str, pronunciations, use_markup: bool):
    """Build the SynthesisInput for one chunk."""
    if use_markup and _is_chirp3(voice_name):
        # Paragraph breaks become context-aware pauses instead of vanishing.
        kwargs = {"markup": chunk.replace("\n\n", " [pause] ").replace("\n", " ")}
    else:
        kwargs = {"text": chunk}

    if pronunciations is not None:
        kwargs["custom_pronunciations"] = pronunciations

    return texttospeech.SynthesisInput(**kwargs)


def _synthesize_chunks(
    client,
    chunks: List[str],
    voice,
    audio_config,
    voice_name: str = "",
    pronunciations=None,
) -> List[bytes]:
    """
    Synthesize multiple text chunks and return audio parts.

    Markup and custom pronunciations are not accepted by every voice and
    locale — Google documents custom pronunciations as rolling out from en-US —
    so the first rejection downgrades the request to plain text for the whole
    run rather than failing the narration.
    """
    audio_parts = []
    use_markup = True

    for i, chunk in enumerate(chunks):
        if len(chunks) > 1:
            chunk_size = len(chunk.encode("utf-8"))
            logger.info("Processing chunk %d/%d (%d bytes)...", i + 1, len(chunks), chunk_size)

        try:
            response = client.synthesize_speech(
                input=_build_synthesis_input(chunk, voice_name, pronunciations, use_markup),
                voice=voice,
                audio_config=audio_config,
            )
        except Exception as e:
            if not (use_markup or pronunciations):
                raise
            logger.warning(
                "Synthesis rejected (%s). Retrying as plain text without custom "
                "pronunciations.",
                e,
            )
            use_markup = False
            pronunciations = None
            response = client.synthesize_speech(
                input=_build_synthesis_input(chunk, voice_name, None, False),
                voice=voice,
                audio_config=audio_config,
            )

        audio_parts.append(response.audio_content)
    return audio_parts


def _concatenate_audio_parts(
    audio_parts: List[bytes],
    output_path: str,
    silence_ms: int = SILENCE_BETWEEN_CHUNKS_MS,
) -> None:
    """
    Write audio parts to file. When multiple WAV chunks are present, merges
    them via the wave module so the result has a single valid RIFF header,
    separated by a short silence so the seams do not sound like cuts.
    Falls back to raw concatenation if the wave module cannot parse the data.
    """
    if len(audio_parts) == 1:
        with open(output_path, "wb") as f:
            f.write(audio_parts[0])
        return

    try:
        buffers = [io.BytesIO(part) for part in audio_parts]
        with open(output_path, "wb") as out_file:
            with wave.open(out_file, "wb") as out_wav:
                silence = b""
                for i, buf in enumerate(buffers):
                    with wave.open(buf, "rb") as in_wav:
                        if i == 0:
                            out_wav.setparams(in_wav.getparams())
                            silence = _silence_frames(in_wav, silence_ms)
                        else:
                            out_wav.writeframes(silence)
                        out_wav.writeframes(in_wav.readframes(in_wav.getnframes()))
    except wave.Error:
        logger.warning("WAV merge failed, falling back to raw concatenation.")
        with open(output_path, "wb") as f:
            for part in audio_parts:
                f.write(part)


def _silence_frames(wav_reader, silence_ms: int) -> bytes:
    """Build silent PCM frames matching a WAV reader's format."""
    if silence_ms <= 0:
        return b""
    frame_count = int(wav_reader.getframerate() * silence_ms / 1000)
    return b"\x00" * (frame_count * wav_reader.getsampwidth() * wav_reader.getnchannels())


def _split_text_for_tts(text: str, max_bytes: int) -> List[str]:
    """
    Split text into chunks that fit within max_bytes (UTF-8).
    Splits on sentence boundaries when possible.

    Args:
        text: Text to split
        max_bytes: Maximum bytes per chunk

    Returns:
        List of text chunks
    """
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return [text]

    chunks = []
    sentences = re.split(r"(?<=[.!?])\s+", text)
    current_chunk = ""

    for sentence in sentences:
        test_chunk = (
            (f"{current_chunk} {sentence}").strip() if current_chunk else sentence
        )

        if len(test_chunk.encode("utf-8")) <= max_bytes:
            current_chunk = test_chunk
        else:
            if current_chunk:
                chunks.append(current_chunk)
            current_chunk = _split_long_sentence(sentence, max_bytes, chunks)

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


def _split_long_sentence(sentence: str, max_bytes: int, chunks: List[str]) -> str:
    """Split a sentence that exceeds max_bytes by words."""
    if len(sentence.encode("utf-8")) <= max_bytes:
        return sentence

    words = sentence.split()
    current_chunk = ""

    for word in words:
        test_word = f"{current_chunk} {word}".strip() if current_chunk else word
        if len(test_word.encode("utf-8")) <= max_bytes:
            current_chunk = test_word
        else:
            if current_chunk:
                chunks.append(current_chunk)
            current_chunk = word

    return current_chunk


# ---------------------------------------------------------------------------
# Local Chatterbox TTS
# ---------------------------------------------------------------------------


def synthesize_audio_local(text: str, output_path: str) -> bool:
    """
    Send text to local Chatterbox TTS API and save to output_path.

    Args:
        text: Text to synthesize
        output_path: Path to save the audio file

    Returns:
        True if successful, False otherwise
    """
    try:
        local_config = config.get("local", {})
        tts_url = local_config.get("tts_api_url")
        tts_voice = local_config.get("tts_voice", "default")
        tts_options = local_config.get("tts_options", {})

        if not tts_url:
            logger.warning("Local TTS URL not configured in config.local.tts_api_url")
            return False

        text = flatten_paragraphs(prepare_text_for_speech(text))
        tts_url = _adjust_url_for_long_text(tts_url, len(text))

        logger.info("Synthesizing audio via %s...", tts_url)

        payload = _build_tts_payload(text, tts_voice, tts_options)
        response = requests.post(tts_url, json=payload, stream=True, timeout=HTTP_TIMEOUT)

        if response.status_code == 200:
            _save_audio_stream(response, output_path)
            _apply_configured_loudness(output_path)
            logger.info("Audio saved to %s", output_path)
            return True
        else:
            logger.error("TTS request failed: %s - %s", response.status_code, response.text)
            return False

    except Exception as e:
        logger.error("Error in local TTS: %s", e)
        return False


def _adjust_url_for_long_text(url: str, text_length: int) -> str:
    """Adjust URL to use /long endpoint for long texts."""
    if text_length >= LOCAL_TTS_LONG_TEXT_THRESHOLD and not url.endswith("/long"):
        logger.info(
            "Text length %d >= %d. Using /long endpoint.",
            text_length, LOCAL_TTS_LONG_TEXT_THRESHOLD,
        )
        return f"{url.rstrip('/')}/long"
    return url


def _build_tts_payload(text: str, voice: str, options: dict) -> dict:
    """Build payload for TTS API request."""
    return {
        "model": "tts-1",
        "input": text,
        "voice": voice,
        "response_format": options.get("response_format", "mp3"),
        "speed": options.get("speed", 1),
        "stream_format": options.get("stream_format", "audio"),
        "exaggeration": options.get("exaggeration", 0.25),
        "cfg_weight": options.get("cfg_weight", 1),
        "temperature": options.get("temperature", 0.05),
        "streaming_chunk_size": options.get("streaming_chunk_size", 50),
        "streaming_strategy": options.get("streaming_strategy", "paragraph"),
        "streaming_buffer_size": options.get("streaming_buffer_size", 1),
        "streaming_quality": options.get("streaming_quality", "balanced"),
    }


def _save_audio_stream(response, output_path: str) -> None:
    """Save streaming audio response to file."""
    with open(output_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=1024):
            if chunk:
                f.write(chunk)


# ---------------------------------------------------------------------------
# Loudness
# ---------------------------------------------------------------------------

# Nothing on the playback side can make the speaker louder: pygame's
# set_volume tops out at 1.0, which is the file as it was synthesized. The
# only lever left is the samples themselves, and the safe way to lift them is
# to scale until the loudest one sits just under full scale — a fixed gain has
# no idea how much headroom a given take left and eventually clips it.
#
# This also supersedes google.tts_options.volume_gain_db: whatever level
# Google hands back, normalizing to a fixed peak lands on the same place, so
# the two knobs together are just the second one.
FULL_SCALE_16BIT = 32767

#: Peak the samples are scaled to when normalization is off but a caller asks
#: for it explicitly. A dB below full scale leaves the DAC some room.
DEFAULT_PEAK_DBFS = -1.0


def _apply_configured_loudness(path: str) -> None:
    """Normalize the freshly synthesized file, if config.json asks for it.

    Absent ``normalize_peak_dbfs`` means the audio is left at whatever level
    the voice produced, which is what someone who has not tuned this wants.
    """
    peak_dbfs = config.get("normalize_peak_dbfs")
    if peak_dbfs is None:
        return

    if not path.lower().endswith(".wav"):
        logger.info(
            "Normalization reads PCM, so it skips %s. Set response_format to "
            "'wav' for this mode if you want the level raised.",
            os.path.basename(path),
        )
        return

    try:
        normalize_wav_peak(path, float(peak_dbfs))
    except Exception as e:
        # A file at the wrong level still plays; failing to normalize it must
        # not cost the DJ the commentary.
        logger.warning("Could not normalize %s: %s", path, e)


def normalize_wav_peak(path: str, peak_dbfs: float = DEFAULT_PEAK_DBFS) -> bool:
    """
    Scale a 16-bit WAV in place so its loudest sample sits at ``peak_dbfs``.

    Args:
        path: Path to the WAV file, rewritten in place
        peak_dbfs: Target peak in dB below full scale (negative, e.g. -1.0)

    Returns:
        True when the file was rewritten, False when it was left alone.
    """
    try:
        with wave.open(path, "rb") as wav:
            params = wav.getparams()
            frames = wav.readframes(wav.getnframes())
    except wave.Error as e:
        logger.warning("%s is not a WAV this module can read: %s", path, e)
        return False

    if params.sampwidth != 2:
        logger.warning(
            "Only 16-bit WAV can be normalized; %s is %d-bit.",
            path,
            params.sampwidth * 8,
        )
        return False

    samples = array.array("h")
    if samples.itemsize != 2:
        logger.warning("No 16-bit array type on this platform; skipping.")
        return False

    samples.frombytes(frames)
    # WAV is little-endian on every platform; array reads native order.
    if sys.byteorder == "big":
        samples.byteswap()

    if not samples:
        return False

    peak = max(max(samples), -min(samples))
    if peak <= 0:
        logger.info("Audio is silent, nothing to normalize.")
        return False

    target = FULL_SCALE_16BIT * (10.0 ** (peak_dbfs / 20.0))
    factor = target / peak
    if factor <= 1.0:
        logger.info(
            "Audio already peaks at %.1f dBFS, at or above the %.1f target.",
            20 * math.log10(peak / FULL_SCALE_16BIT),
            peak_dbfs,
        )
        return False

    scaled = array.array(
        "h",
        [
            max(-FULL_SCALE_16BIT, min(FULL_SCALE_16BIT, int(sample * factor)))
            for sample in samples
        ],
    )
    if sys.byteorder == "big":
        scaled.byteswap()

    with wave.open(path, "wb") as out:
        out.setparams(params)
        out.writeframes(scaled.tobytes())

    logger.info(
        "Normalized %s: %.1f dBFS -> %.1f dBFS (x%.2f)",
        os.path.basename(path),
        20 * math.log10(peak / FULL_SCALE_16BIT),
        peak_dbfs,
        factor,
    )
    return True


# ---------------------------------------------------------------------------
# Audio Playback
# ---------------------------------------------------------------------------


def _ensure_mixer() -> None:
    """Initialize pygame mixer once; subsequent calls are no-ops."""
    global _mixer_initialized
    if not _mixer_initialized:
        pygame.mixer.init()
        _mixer_initialized = True


def _play_audio_file_locked(file_path: str) -> None:
    """Play a file to completion. The caller must hold the playback lock."""
    logger.info("Playing audio: %s", file_path)
    _ensure_mixer()
    pygame.mixer.music.load(file_path)
    try:
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(AUDIO_POLL_INTERVAL)
    finally:
        pygame.mixer.music.unload()


def _play_opening_audio_locked() -> None:
    """Try the configured intro without preventing the commentary on failure."""
    try:
        opening_path = config.get("opening_audio_path")
        if not opening_path:
            logger.info("No opening_audio_path configured. Skipping opening audio.")
            return

        audio_file = get_project_root() / opening_path
        if not audio_file.is_file():
            logger.warning("Opening audio file not found: %s", audio_file)
            return

        _play_audio_file_locked(str(audio_file))
    except Exception as e:
        logger.warning("Error playing opening audio: %s", e)


def play_audio(file_path: str) -> None:
    """
    Plays the audio file using pygame without deleting it.
    Designed to run in a thread.

    Args:
        file_path: Path to the audio file to play
    """
    try:
        with _playback_lock:
            _play_audio_file_locked(file_path)
    except ImportError:
        logger.error("pygame is not installed.")
    except Exception as e:
        logger.error("Error playing audio: %s", e)


def play_and_delete(file_path: str, *, play_opening_audio: bool = False) -> bool:
    """Play a ready commentary (optionally with its intro), then delete it."""
    try:
        # Keep the intro and commentary together even with concurrent requests.
        with _playback_lock:
            if play_opening_audio:
                _play_opening_audio_locked()
            _play_audio_file_locked(file_path)
        _delete_file(file_path)
        return True
    except ImportError:
        logger.error("pygame is not installed.")
    except Exception as e:
        logger.error("Error playing audio: %s", e)
    return False


def _delete_file(file_path: str) -> None:
    """Delete a file, handling errors gracefully."""
    try:
        os.remove(file_path)
        logger.info("Deleted played file: %s", file_path)
    except Exception as e:
        logger.warning("Could not delete %s: %s", file_path, e)
