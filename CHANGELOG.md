# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Releases before 1.6.0 predate this file; see the git history for those.

## [Unreleased]

## [2.1.0] - 2026-12-23

Radio commentary now starts from sourced details about the music, its makers,
and the stories behind the recordings.

### Added

- MusicBrainz prefetch and a local metadata cache for tracks, plus sourced
  editorial notes under `config/music_notes.json`.
- Wikipedia context about matching tracks and artists, fetched in the background
  while the music plays and cached locally. Editorial notes take precedence.

### Changed

- Gemini 3.8 Flash is the default Google model.
- Italian and English prompts develop one sourced story per intervention. With
  the bundled prompts, sets with only a catalog date or no unused context close
  without commentary. An editorial note can go to speech directly when the
  model returns an unusable script.
- The speaker's history supplies recent tracks, the latest completed broadcast,
  and topics and used facts from the broadcast window. Set closure records the
  playlist and completed playback records the script, including buffered audio.
- Older history files still supply recent tracks. Scripts from those files
  count as broadcasts only if a playback receipt had been recorded.

### Removed

- Removed Google Search grounding from the model. The app supplies the sources
  used to write the script.
- Removed the internal paths that could store commentary at set closure or add
  it without the playback receipt.

### Fixed

- An explicit history reset removes persisted history regardless of the
  current memory and persistence settings.

## [1.7.0] - 2026-09-08

The speaker remembers the night and has room for a monologue.

### Added

- Session memory (`history.py`): each closed session, with its songs and the
  generated commentary, is kept in a rolling window of the last
  `memory.window_minutes` (default 30) and handed to the next prompt as
  `{recent_context}`. The speaker can call back to an earlier track and is told
  not to repeat an anecdote it has already used tonight.
- The window is mirrored to `data/history.json`, so restarting the server
  mid-evening does not cost the speaker the last half hour. Turn it off with
  `memory.persist`.
- `--memory` / `--no-memory` on the `songs-teller` command line, overriding
  `memory.enabled` for a night without editing the configuration. The startup
  banner reports which one is in force.
- `narration_length: "extended"` (~100 s, 250 words) for a monologue with a
  real arc. It is the new default in the shipped configuration.

### Changed

- Both prompts ask for a story rather than a recap: an opening hook, stories
  and recent news in the middle, a closing line that ties the set together —
  with two or three tracks given room for detail.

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
