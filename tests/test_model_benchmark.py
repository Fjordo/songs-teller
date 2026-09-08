"""
Live benchmark of Google models on the real narration prompt.

Deselected from the normal suite: these tests call the Gemini API, so they need
a key, spend free-tier quota and take about a minute. Run them when picking a
model — after a new one ships, or when the wait between sets starts to hurt:

    pytest -m benchmark -s

``-s`` matters: the comparison table is printed, not asserted, because which
model is *best* is a judgement call. What is asserted is the contract every
candidate must meet — it answers, it respects the length budget, and its text
survives the speech pipeline.

Override the candidate list with a comma-separated environment variable:

    SONGS_TELLER_BENCH_MODELS=gemini-3.5-flash,gemma-4-31b-it pytest -m benchmark -s
"""

import os
import time
from collections import namedtuple

import pytest

from songs_teller import llm, narration, text_prep, tts
from songs_teller.config import config, load_config

pytestmark = pytest.mark.benchmark

# Models to compare. Ordered fastest-first based on the last measured run; a
# 404 here simply means the key has no access to that model, which the report
# shows rather than treating as a failure.
DEFAULT_CANDIDATES = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemma-4-31b-it",
)

BENCH_SONGS = [
    {"artist": "Rihanna", "title": "Umbrella"},
    {"artist": "Lady Gaga", "title": "Born This Way"},
]

# A model that takes longer than this is broken or hung, not merely slow.
LATENCY_CEILING_SECONDS = 90.0
# Above this the wait between sets is noticeable. Reported, not enforced —
# the trade-off against narration quality is the operator's to make.
LATENCY_TARGET_SECONDS = 10.0
# Models overshoot the requested word count a little; ignoring the instruction
# outright is what this catches.
WORD_BUDGET_TOLERANCE = 1.5
# Transient 5xx responses are common on some models and are not the subject
# of this benchmark.
ATTEMPTS = 3

Result = namedtuple("Result", "model latency words text error")


def _candidates():
    override = os.environ.get("SONGS_TELLER_BENCH_MODELS")
    if override:
        return tuple(name.strip() for name in override.split(",") if name.strip())
    return DEFAULT_CANDIDATES


@pytest.fixture(scope="module", autouse=True)
def live_config():
    """Load the real configuration and skip when there is no API key."""
    os.environ.setdefault("DOTENV_PATH", os.path.join("config", ".env"))
    load_config()
    if not os.environ.get("GOOGLE_AI_STUDIO_API_KEY"):
        pytest.skip("GOOGLE_AI_STUDIO_API_KEY not set — live benchmark skipped.")
    return config


@pytest.fixture(scope="module")
def budget():
    return narration.resolve_narration_length()


@pytest.fixture(scope="module")
def prompt(budget):
    return narration.build_prompt(BENCH_SONGS, budget)


def _measure(model, prompt, budget):
    """Call one model, retrying transient failures, and time the call."""
    last_error = None
    for attempt in range(ATTEMPTS):
        try:
            started = time.time()
            text = llm._llm_google(
                model,
                prompt,
                budget["max_output_tokens"],
                config.get("google", {}).get("thinking_level"),
            )
            latency = time.time() - started
            if text:
                return Result(model, latency, len(text.split()), text, None)
            last_error = "empty response"
        except Exception as e:
            last_error = str(e)[:120]
            time.sleep(2)
    return Result(model, None, 0, "", last_error)


def _assert_narration_contract(result, budget):
    """Every usable answer must fit the budget and survive the speech pipeline."""
    trimmed = narration.enforce_length(result.text, budget)
    spoken = tts.prepare_text_for_speech(trimmed)

    assert spoken, "%s produced nothing to speak" % result.model
    assert len(result.text.split()) <= budget["max_words"] * WORD_BUDGET_TOLERANCE, (
        "%s ignored the length instruction: %d words for a %d-word budget"
        % (result.model, result.words, budget["max_words"])
    )
    for marker in ("**", "* ", "#", "```", "==", "—"):
        assert marker not in spoken, (
            "%s left %r in the text sent to the speech engine" % (result.model, marker)
        )
    assert not text_prep._EMOJI_RE.search(spoken), (
        "%s left an emoji in the text sent to the speech engine" % result.model
    )


class TestConfiguredModel:
    """The model actually in config.json has to do the job."""

    def test_answers_within_the_narration_contract(self, prompt, budget, live_config):
        model = live_config["google"]["llm_model"]
        result = _measure(model, prompt, budget)

        print("\nConfigured model: %s" % model)
        if result.error:
            pytest.fail("%s never answered: %s" % (model, result.error))

        print("  latency: %.1fs | words: %d" % (result.latency, result.words))
        print("  %s" % result.text.strip().replace("\n", " ")[:200])

        assert result.latency < LATENCY_CEILING_SECONDS, (
            "%s took %.1fs — that is a hang, not a slow model."
            % (model, result.latency)
        )
        if result.latency > LATENCY_TARGET_SECONDS:
            print(
                "  NOTE: %.1fs is above the %.0fs target — run the comparison below."
                % (result.latency, LATENCY_TARGET_SECONDS)
            )
        _assert_narration_contract(result, budget)


class TestCandidateComparison:
    """Rank the candidates so the model choice rests on measurements."""

    def test_compare_candidates(self, prompt, budget):
        results = [_measure(model, prompt, budget) for model in _candidates()]

        answered = [r for r in results if not r.error]
        _print_report(results, budget)

        assert answered, "No candidate model answered — check the API key or quota."

        for result in answered:
            _assert_narration_contract(result, budget)


def _print_report(results, budget):
    """Print the comparison table and each model's narration."""
    print(
        "\n\nNarration budget: ~%ds, %d words (%d max output tokens)\n"
        % (budget["seconds"], budget["max_words"], budget["max_output_tokens"])
    )
    print("%-26s %10s %8s   %s" % ("MODEL", "LATENCY", "WORDS", "STATUS"))
    print("-" * 78)
    for r in sorted(results, key=lambda r: (r.latency is None, r.latency or 0)):
        if r.error:
            print("%-26s %10s %8s   %s" % (r.model, "-", "-", r.error))
        else:
            flag = "slow" if r.latency > LATENCY_TARGET_SECONDS else "ok"
            print("%-26s %9.1fs %8d   %s" % (r.model, r.latency, r.words, flag))

    for r in results:
        if not r.error:
            print("\n=== %s ===" % r.model)
            print(r.text.strip())
