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

Both accept `--memory` / `--no-memory`, which override `memory.enabled` in
`config.json` for that run: with the memory off, every set is commented on its
own, with no knowledge of the previous ones.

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

Both fields are required and must not exceed **200 characters**.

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

---

### DELETE /api/session

Throw the current set away without commenting it. This is what
`POST /api/session/reset` used to do with `"process": false`.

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

Forget the earlier sets of the night, on disk as well.

This is the context the LLM actually carries: the rolling window of recent
sessions that reaches the prompt as `{recent_context}`, persisted to
`data/history.json`. Its size is `memory.window_minutes` in `config.json`.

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

Note that this frees memory; it clears no context. The context lives in the
history window above, and unloading the model never touched it.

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
  "memory": { "enabled": true, "window_minutes": 30 }
}
```

`memory` is what the speaker remembers of the earlier sets of the night; the
README covers it and the rest of the keys in full.

See `config/.env.example` for all environment variables.
