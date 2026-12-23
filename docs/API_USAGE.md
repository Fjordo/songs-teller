# Song Teller API — Quick Start

## Installation

```bash
pip install -e ".[dev]"
```

## Running the API Server

```bash
# Installed console script
songs-teller

# Or as a module
python -m songs_teller.api
```

Both accept `--memory` and `--no-memory`, which override `memory.enabled` in
`config.json` for that run. With memory disabled, the speaker uses the current
set, editorial notes and any facts available through the separate `musicbrainz`
setting. MusicBrainz supplies track metadata, while speaker memory supplies
earlier tracks and completed broadcasts.

The server starts on `http://localhost:5000` (all interfaces — restrict with
`host="127.0.0.1"` in `api.py` if only local access is needed).

## Authentication

Authentication is **optional**. Set the `API_KEY` environment variable to enable it:

```env
API_KEY=your-secret-key
```

When set, every request must include the header:

```http
X-Api-Key: your-secret-key
```

Requests missing or carrying an incorrect key receive **401 Unauthorized**.
When `API_KEY` is not set the server operates in open/dev mode with no auth.

`GET /api/health` is the one exception: it answers without a key, so a probe can
tell a server that is down from one that is up and refusing the key.

## API Endpoints

| Method   | Path                   | Purpose                                  |
| -------- | ---------------------- | ---------------------------------------- |
| `GET`    | `/api/health`          | Liveness — no API key required           |
| `POST`   | `/api/session/songs`   | Add a song to the current set            |
| `GET`    | `/api/session`         | Current set status                       |
| `POST`   | `/api/session/comment` | Close the set and have it commented      |
| `DELETE` | `/api/session`         | Discard the set without commenting       |
| `DELETE` | `/api/history`         | Forget the earlier sets of the night     |
| `POST`   | `/api/llm/unload`      | Free the local model from VRAM           |

---

### GET /api/health

Liveness probe. Touches neither the LLM nor the disk, and is answered whether or
not `API_KEY` is set.

**Response:**

```json
{
  "status": "ok",
  "version": "2.0.0"
}
```

---

### POST /api/session/songs

Add a song to the current set.

**Request headers (when `API_KEY` is set):**

```http
X-Api-Key: your-secret-key
```

**Request body:**

```json
{
  "artist": "Iron Maiden",
  "title": "The Prisoner"
}
```

Both fields must be nonempty strings of up to **200 characters**. When
`musicbrainz` is enabled, accepting a new track queues a background lookup.
The response returns independently of the lookup.

**Response — success:**

```json
{
  "status": "success",
  "message": "Song added",
  "total_songs": 1
}
```

**Response — duplicate:**

```json
{
  "status": "skipped",
  "message": "Song already in session",
  "total_songs": 1
}
```

---

### GET /api/session

Return the set being built right now.

**Response:**

```json
{
  "song_count": 2,
  "started_at": "2026-01-14T20:30:00",
  "last_updated": "2026-01-14T20:31:00",
  "songs": [
    {
      "artist": "Iron Maiden",
      "title": "The Prisoner",
      "timestamp": "2026-01-14T20:30:00"
    }
  ]
}
```

---

### POST /api/session/comment

Close the current set and have it commented. The songs are snapshotted and the
set emptied under one lock — a track arriving mid-call joins the next set
instead of vanishing — and the response returns **200** straight away: the LLM
and TTS run **asynchronously** in the background.

**Request body (optional; the body itself may be omitted):**

```json
{
  "play_opening_audio": false
}
```

**Response:**

```json
{
  "status": "success",
  "message": "Set closed, commentary in progress",
  "songs_commented": 3
}
```

An empty set answers 200 with `"songs_commented": 0` and reaches no LLM.

With memory enabled, the speaker records the track list at set close. The
script and its facts enter broadcast history after audio playback finishes.
With `play_opening_audio: true`, the configured intro plays immediately before
the commentary, only once the commentary audio is ready. With `buffer_audio: true`,
playback takes place during the next nonempty set's comment break; that request's
`play_opening_audio` flag controls the intro for the buffered commentary.

---

### DELETE /api/session

Discard the current set without generating commentary.

**Response:**

```json
{
  "status": "success",
  "message": "Set discarded",
  "songs_discarded": 3
}
```

---

### DELETE /api/history

Clear the speaker's track and broadcast history and remove the saved
`data/history.json`, including when memory is disabled for this run. The current
playlist and the MusicBrainz cache are independent of this history.

**Response:**

```json
{
  "status": "success",
  "message": "History cleared"
}
```

---

### POST /api/llm/unload

Free the local model from VRAM (Ollama `keep_alive: 0`).

Only `"local"` mode has a model to unload — in `"google"` mode the LLM is a
remote service — so any other mode answers **409** rather than reaching for
localhost. An Ollama that cannot be reached answers **502**.

Use `DELETE /api/history` to clear the speaker's history.

**Response:**

```json
{
  "status": "success",
  "message": "Model unloaded"
}
```

---

## Configuration

Edit `config/config.json` to switch between Google (cloud) and local modes:

```json
{
  "mode": "google",
  "save_session": false,
  "play_audio": true,
  "buffer_audio": false,
  "musicbrainz": true,
  "memory": {
    "enabled": true,
    "window_minutes": 30,
    "evening_minutes": 360,
    "max_sessions": 4,
    "persist": true
  }
}
```

See the [session memory guide](../README.md#session-memory) for the history
windows and [musical facts](../README.md#musical-facts) for lookup and note setup.

See `config/.env.example` for all environment variables.
