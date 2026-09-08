# Songs Teller

**Songs Teller** is an intelligent audio session tracker for DJs. It receives real-time song information via REST API, accumulates a session, and when the session is reset it uses an LLM (Google Gemini or local Ollama) to generate DJ-style commentary about the played music, then synthesises it to audio via Google Cloud TTS or a local Chatterbox-compatible service.

## Features

- **Real-time song tracking** — add songs to a session via a simple REST API
- **Session management** — tracks start time, duration, and song history; detects duplicates
- **AI commentary** — generates radio DJ-style narration using Google Gemini or local Ollama
- **Text-to-Speech** — synthesises audio via Google Cloud TTS or a Chatterbox-compatible service
- **Italian or English** — one `language` setting picks the prompt, the voice and the text rules
- **Narration length** — `short` (~15 s), `medium` (~30 s), `long` (~45 s) or `extended` (~100 s, 275 words), which also bounds generation time
- **Session memory** — the speaker remembers the last half hour of sets, calls back to them and does not tell the same anecdote twice
- **Grounded facts** — Gemini checks dates, anniversaries and news with Google Search before putting them on air
- **Speech-ready text** — markdown, emoji and abbreviations are stripped or expanded before synthesis
- **Pronunciation lexicon** — teach the voice how to say "Radiohead" instead of reading it letter by letter
- **Async processing** — session resets return immediately; LLM + TTS run in the background
- **Audio buffering** — pre-generates commentary for the next session while the current one is playing
- **Optional authentication** — protect the API with a static key via `API_KEY` env variable
- **Customisable prompt** — edit `config/prompt.it.txt` to change the AI persona and style

## Architecture

| Layer | Technology |
| ----- | ---------- |
| Backend | Python 3.8+, Flask |
| LLM (cloud) | Google Gemini via LangChain |
| LLM (local) | Ollama (Llama 3, Gemma, …) |
| TTS (cloud) | Google Cloud Text-to-Speech |
| TTS (local) | Chatterbox-compatible service |
| Audio playback | pygame |

## Repository Structure

```text
songs-teller/
├── assets/
│   └── audio/
│       └── opening.mp3          # optional intro audio clip
├── config/
│   ├── config.json              # main configuration (mode, language, models, voices…)
│   ├── prompt.it.txt            # LLM instruction template — Italian
│   ├── prompt.txt               # LLM instruction template — English
│   ├── pronunciations.json      # pronunciation lexicon for artist names
│   └── .env.example             # environment variables template
├── data/
│   ├── history.json             # rolling memory of the night (gitignored)
│   └── sessions/                # saved session JSON files (gitignored)
├── docs/
│   ├── API_USAGE.md
│   ├── RUNNING_OLLAMA_LOCALLY.md
│   ├── RUNNING_CHATTERBOX_LOCALLY.md
│   ├── examples/
│   │   └── sample_songs_list.json
│   └── postman/
│       └── songs-teller.postman_collection.json
├── src/
│   └── songs_teller/            # installable Python package
│       ├── api.py               # Flask app factory + main() entry point
│       ├── routes.py            # API route handlers
│       ├── config.py            # configuration loader
│       ├── language.py          # language profiles → prompt file, voice, locale
│       ├── narration.py         # prompt building and length budgets
│       ├── history.py           # rolling memory of the recent sets
│       ├── text_prep.py         # track cleanup, TTS sanitization, pronunciations
│       ├── llm.py               # LLM provider dispatch (Google / Ollama)
│       ├── tts.py               # TTS integration (Google / Chatterbox)
│       └── utils.py             # shared helpers
├── tests/
│   ├── conftest.py
│   └── test_*.py
├── .github/
│   ├── dependabot.yml
│   └── workflows/automatic-tests.yml
└── pyproject.toml
```

## Getting Started

### Prerequisites

- **Python 3.8+**
- For local mode: a running [Ollama](docs/RUNNING_OLLAMA_LOCALLY.md) instance and a [Chatterbox](docs/RUNNING_CHATTERBOX_LOCALLY.md) TTS service
- For Google mode: a Google AI Studio API key and a Google Cloud service account JSON with TTS permissions

### Installation

```bash
git clone <repo-url>
cd songs-teller

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -e .
```

For development (includes pytest, black, flake8, mypy):

```bash
pip install -e ".[dev]"
```

### Configuration

#### 1. Environment variables

```bash
# Windows
copy config\.env.example config\.env
# Linux / macOS
cp config/.env.example config/.env
```

Edit `config/.env`:

```env
# Required for Google mode
GOOGLE_AI_STUDIO_API_KEY=your_api_key_here

# Optional: enable API key authentication
API_KEY=
```

#### 2. `config/config.json`

Choose `"mode": "google"` or `"mode": "local"` and fill in the relevant section:

```json
{
    "mode": "google",
    "language": "it",
    "narration_length": "extended",
    "google": {
        "llm_model": "gemini-3.5-flash-lite",
        "search_grounding": true,
        "tts_key_path": "your-service-account.json",
        "voices": {
            "it": { "tts_voice": "it-IT-Chirp3-HD-Charon", "tts_language_code": "it-IT" },
            "en": { "tts_voice": "en-US-Chirp3-HD-Charon", "tts_language_code": "en-US" }
        },
        "tts_options": {
            "response_format": "wav",
            "speaking_rate": 1.10,
            "volume_gain_db": 0.0
        }
    },
    "local": {
        "llm_api_url": "http://localhost:11434",
        "llm_model": "llama3.1",
        "tts_api_url": "http://localhost:4123/v1/audio/speech"
    },
    "memory": {
        "enabled": true,
        "window_minutes": 30,
        "max_sessions": 4,
        "persist": true
    },
    "play_audio": true,
    "normalize_peak_dbfs": -1.0,
    "save_session": false,
    "buffer_audio": false,
    "opening_audio_path": "assets/audio/opening.mp3"
}
```

| Key | Description |
| --- | ----------- |
| `language` | `it` or `en`. Picks the prompt file, the Google voice and the abbreviation rules. |
| `narration_length` | `short` (~15 s, 40 words), `medium` (~30 s, 85 words), `long` (~45 s, 125 words) or `extended` (~100 s, 275 words). Also caps the model's output tokens, so a shorter setting means a shorter wait between sets. The word budgets assume the configured `speaking_rate`; raising it means more words in the same gap, not a shorter one. |
| `google.llm_model` | The Gemini model. `gemini-3.5-flash-lite` (default) gets 500 requests a day on the free tier against the 20 of `gemini-3.5-flash`, and an evening runs through 20 well before the last set. |
| `google.search_grounding` | `true` (default) lets the model check its facts with Google Search. See the note below. |
| `memory.enabled` | `true` (default) gives the speaker the earlier sets of the night. `--no-memory` overrides it at startup. |
| `memory.window_minutes` | How far back the speaker remembers (default `30`). Older sets drop out. |
| `memory.max_sessions` | How many of those sets reach the prompt (default `4`). |
| `memory.persist` | `true` (default) mirrors the window to `data/history.json`, so a restart mid-evening does not wipe it. |
| `google.thinking_level` | `minimal` (default), `low`, `medium` or `high`. See the note below. |
| `google.voices.<lang>` | The voice and locale used for that language. Omit it to take the built-in default from `language.py`. |
| `google.tts_options` | Passed to Google TTS. `speaking_rate` (0.25–2.0) and `volume_gain_db` are the useful knobs; `pitch` is dropped for Chirp 3 HD voices, which do not support it. Gain is in decibels, not percent, and it is superseded by `normalize_peak_dbfs`: normalizing lands on a fixed peak whatever level Google returned, so with both set only the second one is audible. |
| `normalize_peak_dbfs` | Scales the synthesized samples so the loudest one sits this many dB below full scale (`-1.0` is a good default). Omit the key to leave the audio at whatever level the voice produced. This is the only way to make the speaker **louder**: pygame plays a file at the level it was recorded at and its `set_volume` tops out at 1.0, the original signal. Reads PCM, so it applies to WAV output only. |
| `prompt_file` | Optional. Overrides the language's prompt, for a custom persona. |

> **Reasoning models and `thinking_level`.** Some models reason before answering, and a narration-sized token budget is small enough that they can spend all of it thinking and return nothing at all — an empty commentary and a silent session. `gemma-4-31b-it` does exactly this: 497 reasoning tokens, `finish_reason: MAX_TOKENS`, no answer. `thinking_level: "minimal"` keeps the model on the answer, which is also what you want for latency, since the wait between sets is the part a DJ actually feels. Note that `gemma-4-31b-it` rejects the older `thinking_budget` parameter outright (`400 INVALID_ARGUMENT`); `thinking_level` is the one it accepts. Models that support neither are retried automatically without the setting.

> **Grounding and invented facts.** Asking for "actual news about the tracks" from a model's training data is asking for plausible inventions: a tour that was never announced, an anniversary off by a year. With `search_grounding` the Gemini 3.x models check names, dates and news against Google Search before writing, which is what makes the anniversaries and live dates in the commentary worth putting on air. It needs a project with billing enabled: on the free tier every grounded call comes back `429 RESOURCE_EXHAUSTED` no matter what the model's own quota says, because the tool is metered apart from the model and the per-model rows of the AI Studio dashboard account for none of it. Rather than failing, the call is retried ungrounded and grounding is then dropped for the rest of the session — the Google SDK spends some thirty seconds retrying the 429 by itself before the fallback gets control, and paying that once a night rather than once a set is the whole point of remembering. Restart to ask for grounding again, which is also how a newly enabled billing account is picked up. Open models served through the same API — `gemma-4-31b-it` — do not support the tool at all and take the same ungrounded path.

### Session memory

The speaker is no longer stateless. Each closed session is recorded — its songs and the commentary that was actually spoken — into a rolling window of the last `window_minutes`, and the next prompt carries it as context. That buys three things: it can call back to an earlier track ("dopo il pezzo dei Radiohead di poco fa..."), it can notice the set changing direction, and it is told in as many words not to repeat an anecdote it has already told tonight.

The window lives in memory and is mirrored to `data/history.json`, so restarting the server mid-evening does not cost the speaker the last half hour. Nothing older than the window is kept, so last night's sets never resurface.

To comment every set on its own, turn the memory off — either in `config.json` (`memory.enabled`) or, for one night only, on the command line:

```bash
songs-teller --no-memory   # every set stands alone
songs-teller --memory      # the default, stated explicitly
```

The startup banner shows which one is in force.

#### 3. Google Cloud credentials (Google mode only)

Place the service account JSON file in `config/` and set its name in `config.json` under `google.tts_key_path`.

### Speech quality

The commentary is written by a model and read by a machine, so the text is prepared before synthesis: markdown, emoji and `=== banners ===` are stripped, em dashes become commas, `feat.` / `&` / `%` are spelled out, and bullet lists get the punctuation they need to be read as separate sentences. Tagging noise from the DJ software — `(Remastered 2011)`, `- Radio Edit`, `(Official Video)` — is removed from the track list before it ever reaches the model.

Names remain the hard part: an Italian voice reading "Radiohead" with Italian vowels does not sound like the band. `config/pronunciations.json` fixes that:

```json
{
  "language": "it",
  "mode": "respell",
  "entries": {
    "Radiohead": { "respell": "Reidio Hed", "ipa": "ˈreɪdioʊhɛd" }
  }
}
```

- **`respell`** (default) replaces the phrase in the text with a phonetic spelling in the target language. It works with every voice and backend, because the engine only ever sees ordinary text. Check the entries by ear and adjust — accented vowels mark the stressed syllable.
- **`ipa`** sends the phrase to Google as a custom pronunciation instead. It is more precise, but Google documents custom pronunciations as rolling out from `en-US`, and the local Chatterbox backend ignores them. If the API rejects the request it automatically falls back to plain text, so nothing is lost either way.
- **`off`** disables the lexicon.

A lexicon that declares a `language` is skipped when another one is active — an Italian respelling read by an English voice would be worse than the original.

## Usage

### Start the server

```bash
# Recommended — uses the installed console script
songs-teller

# Without the memory of the earlier sets
songs-teller --no-memory

# Alternative — run as a Python module
python -m songs_teller.api
```

The server starts on `http://localhost:5000`.

### API quick reference

See [docs/API_USAGE.md](docs/API_USAGE.md) for the full reference including authentication headers.

```powershell
# Is the server up? (answers even when API_KEY is set)
Invoke-RestMethod -Uri "http://localhost:5000/api/health"

# Add a song
Invoke-RestMethod -Method Post -Uri "http://localhost:5000/api/session/songs" `
  -Body (@{artist="Pink Floyd"; title="Time"} | ConvertTo-Json) `
  -ContentType "application/json"

# Check the set being built
Invoke-RestMethod -Uri "http://localhost:5000/api/session"

# Close the set and trigger AI commentary (returns immediately)
Invoke-RestMethod -Method Post -Uri "http://localhost:5000/api/session/comment" `
  -Body (@{play_opening_audio=$true} | ConvertTo-Json) `
  -ContentType "application/json"

# Throw the set away instead, without commenting it
Invoke-RestMethod -Method Delete -Uri "http://localhost:5000/api/session"

# Forget the earlier sets of the night
Invoke-RestMethod -Method Delete -Uri "http://localhost:5000/api/history"
```

### Authentication

When `API_KEY` is set in `.env`, add the header to every request:

```powershell
-Headers @{"X-Api-Key" = "your-secret-key"}
```

## Testing

```bash
# Run all tests
pytest

# With coverage report
pytest --cov=songs_teller --cov-report=html
```

### Choosing a model

`tests/test_model_benchmark.py` measures the candidate models on the real narration prompt, so the choice rests on numbers rather than on the release notes. It is deselected by default — it calls the live API, needs `GOOGLE_AI_STUDIO_API_KEY` and spends free-tier quota — so run it explicitly when a new model ships or when the wait between sets starts to hurt:

```bash
pytest -m benchmark -s
```

`-s` shows the comparison table and each model's narration. What the test asserts is the contract every candidate must meet: it answers, it respects the word budget, and its text survives the speech pipeline with no markdown or emoji left in it. Which model reads *best* is a judgement call left to you. Override the candidate list with a comma-separated variable:

```bash
SONGS_TELLER_BENCH_MODELS=gemini-3.5-flash,gemma-4-31b-it pytest -m benchmark -s
```

Measured over several runs on the same two songs and a `medium` budget:

| Model | Latency | Words | Notes |
| --- | --- | --- | --- |
| `gemini-3.1-flash-lite` | 2.1–3.3 s | 80–82 | has dropped apostrophes in Italian ("c era", "un icona") |
| `gemini-3.5-flash` | 2.7–3.2 s | 77–80 | real anecdotes, correct Italian — the current default |
| `gemini-3.5-flash-lite` | 2.5–2.8 s | 83–85 | content quality varies run to run |
| `gemma-4-31b-it` | 15–43 s | 74–77 | reasoning model, generic, no search grounding — the call degrades to ungrounded |

Latency is worth sampling more than once: the Flash models land within a few tenths of a second of each other every time, while `gemma-4-31b-it` has ranged from 15 s to 43 s across runs and returned a `500` on three separate occasions. Content quality varies between runs too, so read the narrations, not just the table.

## Documentation

| Document | Description |
| -------- | ----------- |
| [docs/API_USAGE.md](docs/API_USAGE.md) | Full API reference with request/response examples |
| [docs/RUNNING_OLLAMA_LOCALLY.md](docs/RUNNING_OLLAMA_LOCALLY.md) | Set up a local Ollama LLM |
| [docs/RUNNING_CHATTERBOX_LOCALLY.md](docs/RUNNING_CHATTERBOX_LOCALLY.md) | Set up a local Chatterbox TTS |
