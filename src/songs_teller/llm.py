"""
LLM integration — Google Gemini and local Ollama.
"""

import logging
import os
import sys
from typing import Dict, List, Optional

import requests
from langchain_google_genai import ChatGoogleGenerativeAI

from songs_teller.config import config
from songs_teller.history import history
from songs_teller.music_facts import MusicFact, music_facts
from songs_teller.narration import build_prompt, enforce_length, parse_script, resolve_narration_length
from songs_teller.tts import speak_text
from songs_teller.utils import normalize_ollama_url

logger = logging.getLogger(__name__)

# Constants
DEFAULT_MODE = "google"
DEFAULT_GOOGLE_MODEL = "gemini-3.8-flash"
DEFAULT_LOCAL_MODEL = "llama3.1"
HTTP_TIMEOUT = 240  # seconds — max wait for LLM server response

# Gemma 4 is a reasoning model: left to itself it spends the whole output
# budget thinking and never reaches the answer. A DJ hand-off is not a problem
# that needs deliberation, and the wait between sets is what gets noticed, so
# thinking is kept to a minimum. Note that this model rejects `thinking_budget`
# outright — `thinking_level` is the parameter it accepts.
DEFAULT_THINKING_LEVEL = "minimal"
FLASH_38_REASONING_HEADROOM = 300

# Google Search grounding, the built-in tool Gemini 3.x models accept. It is
# what lets the speaker mention an anniversary or a live date without inventing
# it — the alternative is trusting the model's training cut-off. Open models
# served through the same API (Gemma) do not support it; the call degrades to
# an ungrounded one rather than failing.
GOOGLE_SEARCH_TOOL = {"google_search": {}}

# True once Google Search has answered 429 to a grounded call. The tool is
# metered apart from the model — the free tier runs out of it long before the
# model's own quota, and the AI Studio dashboard shows none of that — so asking
# again on the next set would only buy the SDK's own retry stall before the
# same fallback. A restart clears it, which is also what picks up a newly
# enabled billing account.
_grounding_out_of_quota = False


def process_with_llm(songs: List[Dict[str, str]]) -> None:
    """
    Send the list of songs to the configured LLM for processing.
    Dispatches to Google Gemini or local Ollama based on config mode.

    Args:
        songs: List of song dictionaries with 'artist' and 'title' keys
    """
    if not songs:
        return

    # Recorded before the call: the set was played whether or not the model
    # manages to say anything about it, and the next one should know.
    entry = _remember(songs)

    try:
        mode = config.get("mode", DEFAULT_MODE)
        mode_config = config.get(mode, {})
        model = mode_config.get("llm_model", DEFAULT_GOOGLE_MODEL if mode == "google" else DEFAULT_LOCAL_MODEL)

        narration = resolve_narration_length()
        facts = _available_facts(songs, entry)
        final_prompt = build_prompt(
            songs, narration, recent_context=_recent_context(entry), facts=facts
        )

        content = _call_llm(
            mode, model, mode_config, final_prompt, narration["max_output_tokens"]
        )

        if not content:
            return
        script, topic, fact_ids = parse_script(content, facts)
        spoken = enforce_length(script, narration)
        if not spoken:
            return
        # If the script was cut, its declared topics and facts may have been cut with it.
        receipt = None
        if entry.get("id"):
            receipt = {
                "entry_id": entry["id"],
                "commentary": spoken,
                "topic": topic if spoken == script else "",
                "fact_ids": fact_ids if spoken == script else [],
            }
        if _display_and_speak(spoken, receipt) and receipt:
            record_playback(receipt)
    except Exception as e:
        logger.error("Error in process_with_llm: %s", e)


def _remember(songs: List[Dict[str, str]]) -> Dict:
    """Record the set. A memory failure must not cost the commentary."""
    try:
        return history.remember(songs)
    except Exception as e:
        logger.warning("Could not record the session in memory: %s", e)
        return {}


def record_playback(receipt: Dict) -> None:
    """Commit a receipt only after immediate or buffered audio has finished."""
    if not receipt:
        return
    try:
        history.mark_aired(**receipt)
    except Exception as e:
        logger.warning("Could not record the commentary in memory: %s", e)


def _available_facts(songs: List[Dict[str, str]], current: Dict) -> Dict[str, MusicFact]:
    try:
        facts = music_facts.for_set(songs, history.aired_fact_ids(exclude=current))
        return {f"F{index}": fact for index, fact in enumerate(facts, 1)}
    except Exception as e:
        logger.warning("Could not build musical context: %s", e)
        return {}


def _recent_context(current: Dict) -> str:
    """
    Render what the speaker already knows, minus the set it is about to cover.

    ``current`` is already in the window — it was recorded first so a failed
    call still leaves a trace — and feeding it back as "earlier" would have the
    speaker introducing the songs as old news.
    """
    try:
        return history.format_context(exclude=current)
    except Exception as e:
        logger.warning("Could not build session memory: %s", e)
        return ""


def _call_llm(
    mode: str,
    model: str,
    mode_config: Dict,
    prompt: str,
    max_output_tokens: Optional[int] = None,
) -> Optional[str]:
    """Call the appropriate LLM backend based on mode."""
    if mode == "google":
        if model == DEFAULT_GOOGLE_MODEL and max_output_tokens:
            max_output_tokens += FLASH_38_REASONING_HEADROOM
        return _llm_google(
            model,
            prompt,
            max_output_tokens,
            mode_config.get("thinking_level", default_google_thinking_level(model)),
            mode_config.get("search_grounding", False),
        )
    return _llm_local(model, mode_config, prompt, max_output_tokens)


def default_google_thinking_level(model: str) -> str:
    return "low" if model == DEFAULT_GOOGLE_MODEL else DEFAULT_THINKING_LEVEL


def _safe_print(text: str) -> None:
    """
    Print text that the console may not be able to encode.

    A Windows console defaults to cp1252 and an emoji from the model raises
    UnicodeEncodeError there — which would otherwise swallow the whole
    narration on its way to the speaker.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(text.encode(encoding, errors="replace").decode(encoding))


def _display_and_speak(content: str, receipt: Optional[Dict] = None) -> bool:
    """Display LLM content to stdout and synthesise audio if enabled."""
    print(f"\n{'=' * 20} LLM Analysis {'=' * 20}\n")
    _safe_print(content)
    print(f"\n{'=' * 54}\n")
    return speak_text(content, receipt)


def _llm_google(
    model: str,
    prompt: str,
    max_output_tokens: Optional[int] = None,
    thinking_level: Optional[str] = DEFAULT_THINKING_LEVEL,
    search_grounding: bool = True,
) -> Optional[str]:
    """
    Call a Google model via LangChain.

    Args:
        model: Model name to use
        prompt: The prompt to send
        max_output_tokens: Cap on generated tokens, bounding the wait
        thinking_level: Reasoning effort, or None to leave it to the model
        search_grounding: Let the model check its facts with Google Search

    Returns:
        LLM response content or None if error
    """
    api_key = os.environ.get("GOOGLE_AI_STUDIO_API_KEY")
    if not api_key:
        logger.error("GOOGLE_AI_STUDIO_API_KEY not found in environment. Please set it to use Google LLM.")
        return None

    grounded = search_grounding and not _grounding_out_of_quota

    logger.info(
        "Sending request to Google (%s%s)...",
        model,
        ", grounded" if grounded else "",
    )
    client_kwargs = {
        "model": model,
        "google_api_key": api_key,
        "temperature": 0.7,
        "max_output_tokens": max_output_tokens,
    }
    if thinking_level:
        client_kwargs["thinking_level"] = thinking_level

    invoke_kwargs = {"tools": [GOOGLE_SEARCH_TOOL]} if grounded else {}

    response = _invoke_google(model, client_kwargs, prompt, invoke_kwargs)
    content = _extract_text(getattr(response, "content", response))

    if not content:
        _log_empty_response(response)
    return content


def _invoke_google(
    model: str, client_kwargs: Dict, prompt: str, invoke_kwargs: Dict
):
    """
    Send the request, shedding options the model turns out not to accept.

    Grounding goes first and reasoning second: an ungrounded commentary is
    still a commentary, while no answer at all leaves the set in silence.
    """
    global _grounding_out_of_quota

    while True:
        try:
            return ChatGoogleGenerativeAI(**client_kwargs).invoke(prompt, **invoke_kwargs)
        except Exception as e:
            unsupported = _is_unsupported_parameter_error(e)
            out_of_quota = _is_quota_error(e)
            if not unsupported and not out_of_quota:
                raise
            if invoke_kwargs.pop("tools", None) is not None:
                if out_of_quota:
                    # Only the tool is given up on. Shedding `thinking_level`
                    # next would buy nothing against a quota and would spend
                    # another request to find that out.
                    _grounding_out_of_quota = True
                logger.warning(
                    "Model %s %s (%s). "
                    "Retrying ungrounded — facts will come from training data only.",
                    model,
                    "has no Google Search quota left" if out_of_quota
                    else "rejected Google Search grounding",
                    e,
                )
            elif unsupported and client_kwargs.pop("thinking_level", None) is not None:
                logger.warning(
                    "Model %s rejected thinking_level (%s). Retrying without it.",
                    model,
                    e,
                )
            else:
                raise


def _is_unsupported_parameter_error(error: Exception) -> bool:
    """
    True when the API refused the request because of the parameter itself.

    Only that case justifies dropping the reasoning setting and retrying. A
    transient 500 must be left alone: retrying without the setting would let
    the model think its whole budget away and answer nothing.
    """
    message = str(error).lower()
    return "invalid_argument" in message or "not supported" in message


def _is_quota_error(error: Exception) -> bool:
    """
    True when the API refused the request because a quota is exhausted.

    On the free tier this is nearly always Google Search rather than the model:
    the tool has a budget of its own, and a grounded call fails with it long
    before the model's requests-per-day run out.
    """
    message = str(error).lower()
    return "resource_exhausted" in message or (
        "429" in message and "quota" in message
    )


def _extract_text(content) -> str:
    """
    Pull the spoken text out of a response body.

    Reasoning models answer with a list of blocks and only the ``text`` ones
    are meant to be read aloud — the ``thinking`` blocks are the model's
    scratchpad.
    """
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content)

    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return " ".join(part for part in parts if part).strip()


def _log_empty_response(response) -> None:
    """Explain an empty answer instead of leaving the session silent."""
    metadata = getattr(response, "response_metadata", None) or {}
    usage = getattr(response, "usage_metadata", None) or {}
    finish_reason = metadata.get("finish_reason")
    reasoning_tokens = (usage.get("output_token_details") or {}).get("reasoning", 0)

    if finish_reason == "MAX_TOKENS" and reasoning_tokens:
        logger.error(
            "The model spent its entire output budget on reasoning (%d tokens) and "
            "never produced an answer. Set google.thinking_level to 'minimal', or "
            "raise the narration budget.",
            reasoning_tokens,
        )
    else:
        logger.error(
            "LLM returned no usable text (finish_reason=%s, usage=%s).",
            finish_reason,
            usage or "unknown",
        )


def _llm_local(
    model: str,
    mode_config: Dict,
    prompt: str,
    max_output_tokens: Optional[int] = None,
) -> Optional[str]:
    """
    Call local Ollama LLM via REST API.

    Args:
        model: Model name to use
        mode_config: Configuration dictionary for local mode
        prompt: The prompt to send
        max_output_tokens: Cap on generated tokens, bounding the wait

    Returns:
        LLM response content or None if error
    """
    base_url = mode_config.get("llm_api_url", "http://localhost:11434")
    base_url = normalize_ollama_url(base_url)

    url = f"{base_url}/api/generate"
    logger.info("Sending request to Ollama (%s) at %s...", model, base_url)

    payload = {"model": model, "prompt": prompt, "stream": False}
    if max_output_tokens:
        payload["options"] = {"num_predict": max_output_tokens}

    try:
        response = requests.post(
            url,
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return response.json().get("response", "")
    except requests.RequestException as e:
        logger.error("Error calling Ollama: %s", e)
        return None


def force_unload_model(base_url: str, model: str) -> bool:
    """
    Force unload Ollama model to clear context.

    Args:
        base_url: Base URL of Ollama API
        model: Model name to unload

    Returns:
        True if successful, False otherwise
    """
    try:
        base_url = normalize_ollama_url(base_url)
        url = f"{base_url}/api/generate"
        payload = {"model": model, "keep_alive": 0}

        logger.info("Unloading model %s...", model)
        requests.post(url, json=payload, timeout=HTTP_TIMEOUT)
        return True
    except Exception as e:
        logger.warning("Error unloading model: %s", e)
        return False
