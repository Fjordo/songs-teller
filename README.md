# Songs Teller

**Songs Teller** receives tracks over a REST API. When the current set closes, Google Gemini or local Ollama writes a radio script, which Google Cloud TTS or a local Chatterbox-compatible service reads aloud.

## Features

- **Real-time song tracking** — add songs to a session via a simple REST API
- **Session management** — tracks start time, duration, and song history; detects duplicates
- **AI commentary** — Google Gemini or local Ollama writes for Nico Riva, a curious late-night radio host with a dry sense of humour
- **Text-to-Speech** — synthesises audio via Google Cloud TTS or a Chatterbox-compatible service
- **Italian or English** — one `language` setting picks the prompt, the voice and the text rules
- **Narration length** — `short` (~15 s), `medium` (~30 s), `long` (~45 s) or `extended` (~100 s, 275 words), which also bounds generation time
- **Session memory** — recent tracks and the evening's broadcast topics give the next script continuity
- **Sourced facts** — MusicBrainz metadata and editorial notes provide material for the commentary
- **Speech-ready text** — markdown, emoji and abbreviations are stripped or expanded before synthesis
- **Pronunciation lexicon** — teach the voice how to say "Radiohead" instead of reading it letter by letter
- **Async processing** — closing a set returns immediately while script generation and audio run in the background
- **Audio buffering** — pre-generates commentary for the next session while the current one is playing
- **Optional authentication** — protect the API with a static key via `API_KEY` env variable
- **Customisable prompt** — edit `config/prompt.it.txt` (Italian) or `config/prompt.txt` (English) to change the host's persona and style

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
│   ├── music_notes.json         # sourced editorial notes by track and version
│   ├── pronunciations.json      # pronunciation lexicon for artist names
│   └── .env.example             # environment variables template
├── data/
│   ├── history.json             # rolling memory of the night (gitignored)
│   ├── musicbrainz.sqlite3      # metadata lookup cache (gitignored)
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
│       ├── history.py           # played tracks and confirmed broadcasts
│       ├── music_facts.py       # MusicBrainz lookups and editorial notes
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
    "narration_length": "medium",
    "google": {
        "llm_model": "gemini-3.8-flash",
        "thinking_level": "low",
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
    "musicbrainz": true,
    "memory": {
        "enabled": true,
        "window_minutes": 30,
        "evening_minutes": 360,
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
| `google.llm_model` | Gemini model. The default is `gemini-3.8-flash`. |
| `musicbrainz` | Adds metadata about the tracks in the current set. Enabled in the bundled configuration. |
| `wikipedia` | Retrieves musical and historical context. Defaults to the value of `musicbrainz` when omitted. |
| `memory.enabled` | Brings earlier tracks and completed broadcasts into the current set's context. Defaults to `true`. `--no-memory` overrides it at startup. |
| `memory.window_minutes` | Range for recent track callbacks (default `30`). |
| `memory.evening_minutes` | Range for the evening's artists and broadcasts (default `360`). Broadcasts are dated at playback. |
| `memory.max_sessions` | Maximum recent sets used for track callbacks (default `4`). |
| `memory.persist` | `true` (default) mirrors the window to `data/history.json`, so a restart mid-evening does not wipe it. |
| `google.thinking_level` | Reasoning effort. Defaults to `low` for Gemini 3.8 Flash and `minimal` for the older Flash-Lite model. |
| `google.voices.<lang>` | The voice and locale used for that language. Omit it to take the built-in default from `language.py`. |
| `google.tts_options` | Passed to Google TTS. `speaking_rate` (0.25–2.0) and `volume_gain_db` are the useful knobs; `pitch` is dropped for Chirp 3 HD voices, which do not support it. Gain is in decibels, not percent, and it is superseded by `normalize_peak_dbfs`: normalizing lands on a fixed peak whatever level Google returned, so with both set only the second one is audible. |
| `normalize_peak_dbfs` | Scales the synthesized samples so the loudest one sits this many dB below full scale (`-1.0` is a good default). Omit the key to leave the audio at whatever level the voice produced. This is the only way to make the speaker **louder**: pygame plays a file at the level it was recorded at and its `set_volume` tops out at 1.0, the original signal. Reads PCM, so it applies to WAV output only. |
| `prompt_file` | Optional. Overrides the language's prompt, for a custom persona. |

Gemini 3.8 Flash uses `thinking_level: "low"` and has extra room in its token budget for reasoning. The spoken word budget stays the same. Generation uses one model call per set under normal operation. [Active project limits in Google AI Studio](https://aistudio.google.com/rate-limit)

### Musical facts

Songs Teller gathers sources when a track arrives and passes them to the model with the set. It prefers editorial notes from `config/music_notes.json`, followed by English Wikipedia passages about the work or artist. Wikipedia matches require a compatible title and an artist credit for a work, or an unambiguous musical artist page for biographical context. Sources stay in the prompt while the model writes the script in the configured language.

Both lookups run in the background and cache results in `data/musicbrainz.sqlite3`. If the set closes before its first Wikipedia result is ready, the commentary worker gives a pending lookup up to 0.8 seconds. MusicBrainz provides recording catalog metadata at up to one request per second. With the bundled prompts, the app skips commentary when the catalog year is the only result or no new sources are available. An available editorial note can go to speech directly if the model returns an unusable script. [MusicBrainz API usage](https://musicbrainz.org/doc/MusicBrainz_API/FAQ) is free for non-commercial use.

Add verified anecdotes to `config/music_notes.json` with a stable `id`, the track's `artist` and `title`, the `it` and `en` texts and a `source` URL. Match the title as received, including version tags, and reuse the same fact ID if it applies to multiple versions. The prompt uses up to two facts, prioritizing those notes. Custom templates can opt in via `{music_facts}`. The bundled templates return the script, topic and identifiers for the facts used. The speech engine receives just the script.

The bundled editorial notes cover every track in the [example set](docs/examples/sample_songs_list.json), along with other rock, pop and Italian songs.

### Session memory

Each closed set adds its track list to the speaker's history. A script adds its topic and used facts only after playback finishes, including when audio is buffered for the next break. By default the prompt receives track callbacks from the last 30 minutes and artists, topics and the latest completed broadcast from the last six hours. Facts used during that broadcast window are excluded from the next set's notes.

With `memory.persist` enabled, the history survives restarts in `data/history.json`. Upgrading from an earlier version preserves compatible track lists. Only entries with playback confirmation count as broadcasts.

To comment every set on its own, turn the memory off — either in `config.json` (`memory.enabled`) or, for one night only, on the command line:

```bash
songs-teller --no-memory   # every set stands alone
songs-teller --memory      # the default, stated explicitly
```

The startup banner shows the two active windows and whether history is written to disk. To clear stored history, use the [history endpoint](docs/API_USAGE.md#delete-apihistory).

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

The benchmark compares the configured model and the candidates on a pop set without notes, a sourced studio story and a later set with a recurring artist. It checks length and TTS preparation and prints latency, script, topic and fact IDs for editorial review. Use a project with an active Free Tier to keep the run within its quota.

In PowerShell, override the candidate list as follows.

```powershell
$env:SONGS_TELLER_BENCH_MODELS = "gemini-3.8-flash,gemini-3.5-flash-lite"
pytest -m benchmark -s
```

## Documentation

| Document | Description |
| -------- | ----------- |
| [docs/API_USAGE.md](docs/API_USAGE.md) | Full API reference with request/response examples |
| [docs/RUNNING_OLLAMA_LOCALLY.md](docs/RUNNING_OLLAMA_LOCALLY.md) | Set up a local Ollama LLM |
| [docs/RUNNING_CHATTERBOX_LOCALLY.md](docs/RUNNING_CHATTERBOX_LOCALLY.md) | Set up a local Chatterbox TTS |
