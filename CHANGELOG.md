# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Releases before 1.6.0 predate this file; see the git history for those.

## [1.6.0] - 2026-09-08

Italian narration: the commentary is now written and spoken in Italian, and the
text is prepared for the speech engine instead of being handed to it raw.

### Added

- `language` setting (`it` or `en`) as the single switch for the prompt file,
  the Google voice and the text rules. New `language.py` owns the mapping.
- Italian prompt (`config/prompt.it.txt`) and Italian voice defaults
  (`it-IT-Chirp3-HD-Charon`), with per-language voices under `google.voices`.
- `narration_length` — `short` (~15 s), `medium` (~30 s) or `long` (~45 s). It
  shapes the prompt and caps the model's output tokens, bounding the wait
  between sets, with a sentence-boundary trim as a safety net.
- Pronunciation lexicon (`config/pronunciations.json`) so an Italian voice does
  not read "Radiohead" with Italian vowels. Phonetic respelling by default;
  IPA via Google custom pronunciations as an option, with automatic fallback to
  plain text when the API rejects them.
- `google.thinking_level` (default `minimal`) to keep reasoning models on the
  answer instead of on their scratchpad.
- Tunable `speaking_rate`, `volume_gain_db`, `sample_rate_hertz` and
  `effects_profile_id` under `google.tts_options`.
- `narration.py` (prompt building, length budgets) and `text_prep.py` (track
  cleanup, speech sanitization, pronunciations) as separate modules.
- Repeatable model benchmark (`pytest -m benchmark -s`), deselected from the
  default run since it calls the live API.

### Changed

- Default Google model is now `gemini-3.5-flash`. Measured against
  `gemma-4-31b-it` on the real prompt: 2.7–3.2 s versus 15–43 s, with better
  factual content and no `500`s.
- Track metadata is cleaned before it reaches the model: `(Remastered 2011)`,
  `- Radio Edit`, `(Official Video)` and friends are stripped, while meaningful
  parentheticals such as `(Reprise)` survive.
- Chunked Google TTS output is now joined with a short silence, so the seams
  read as a breath rather than a cut.
- Chirp 3 HD voices receive paragraph breaks as `[pause]` markup, and `pitch`
  is dropped for them since they do not support it.
- The startup banner reports the resolved language, voice and narration length.

### Fixed

- Text sanitization now runs for the Google backend too — it previously only
  ran for the local Chatterbox path, so markdown, emoji and `=== banners ===`
  were read out loud or mangled the prosody.
- `response_format` now selects the audio encoding. A `.mp3` file previously
  contained LINEAR16 WAV data, since only the file extension followed the
  setting.
- A reasoning model that spends its whole output budget thinking no longer
  fails silently: the empty answer is explained in the log with the reasoning
  token count and the setting to change.
- An emoji in the model's answer no longer crashes the run on a Windows
  console, where the default cp1252 encoding cannot represent it.
- List items are given closing punctuation so they are read as separate
  sentences rather than one breathless run-on.
- `__version__` in `songs_teller/__init__.py` was stuck at `1.0.0` while
  `pyproject.toml` had moved on. The version now lives in exactly one place —
  `__init__.py` — and `pyproject.toml` reads it through
  `[tool.setuptools.dynamic]`, so the two cannot drift apart again.
