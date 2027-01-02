import asyncio
import hashlib
import json
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from functools import lru_cache
from pathlib import Path

import httpx
import structlog
from google.genai import Client
from google.genai.errors import APIError
from google.genai.types import GenerateContentConfig
from pymongo.asynchronous.database import AsyncDatabase
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_exponential_jitter

from config import Settings, require_secret
from controllers import store
from core.errors import ErrorCode, app_error

log = structlog.get_logger()

PROMPTS = Path("prompts")
FIXTURES = Path("tests/fixtures")
MINUTE = 60.0


def estimate_tokens(text: str) -> int:
    """Estimate tokens as words times 1.5."""
    return -(-len(text.split()) * 3 // 2)


def new_limiter(rpm: int, tpm: int | None = None) -> dict:
    """Create the shared limiter of one provider.

    Args:
        rpm: The most requests in any 60 seconds.
        tpm: The most tokens in any 60 seconds, or None for no token limit.

    Returns:
        The limiter to pass to every call of this provider.
    """
    return {"rpm": rpm, "tpm": tpm, "calls": deque(maxlen=rpm), "lock": asyncio.Lock()}


async def wait_turn(limiter: dict, tokens: int) -> list[float]:
    """Wait until one more request fits in the last minute, then count it.

    Args:
        limiter: The limiter of the provider.
        tokens: The estimated tokens of the request.

    Returns:
        The counted call as [time, tokens]. The caller corrects the tokens when it knows them.
    """
    calls = limiter["calls"]
    async with limiter["lock"]:
        while True:
            now = time.monotonic()
            while calls and now - calls[0][0] >= MINUTE:
                calls.popleft()
            used = sum(call[1] for call in calls)
            fits = limiter["tpm"] is None or not calls or used + tokens <= limiter["tpm"]
            if len(calls) < limiter["rpm"] and fits:
                call = [now, tokens]
                calls.append(call)
                return call
            await asyncio.sleep(calls[0][0] + MINUTE - now + 0.05)


def _status_of(error: BaseException) -> int | None:
    """Read the HTTP status of a failed model call."""
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code
    return error.code if isinstance(error, APIError) else None


def _retry_after(error: BaseException) -> float | None:
    """Read the wait that the provider asked for."""
    response = getattr(error, "response", None)
    value = getattr(response, "headers", {}).get("retry-after", "")
    return float(value) if re.fullmatch(r"\d+(\.\d+)?", value) else None


def _is_temporary(error: BaseException, longest: float) -> bool:
    """Tell whether a retry can help: timeouts, 429 and 5xx, unless the wait is too long."""
    if isinstance(error, httpx.TimeoutException):
        return True
    status = _status_of(error)
    if status is None or not (status == 429 or status >= 500):
        return False
    return (_retry_after(error) or 0) <= longest


async def _call_model[T](
    settings: Settings, provider: str, model: str, send: Callable[[], Awaitable[tuple[T, int]]]
) -> tuple[T, int]:
    """Run one model call with the only retry policy of the app.

    Args:
        settings: The application settings.
        provider: The provider name for the log.
        model: The model name for the log.
        send: Sends the request once and returns the reply with its token count.

    Returns:
        The reply and its token count.

    Raises:
        HTTPException: MODEL_LIMIT_REACHED or MODEL_UNAVAILABLE after the last attempt.
    """
    longest = settings.retry_max_wait_seconds
    backoff = wait_exponential_jitter(initial=1, max=longest, jitter=1)

    def pause(state: RetryCallState) -> float:
        return _retry_after(state.outcome.exception()) or backoff(state)

    started = time.monotonic()
    retrying = AsyncRetrying(
        stop=stop_after_attempt(settings.model_max_attempts),
        retry=retry_if_exception(lambda error: _is_temporary(error, longest)),
        wait=pause,
        reraise=True,
    )
    try:
        reply, tokens = await retrying(send)
    except (httpx.HTTPError, APIError) as error:
        status = _status_of(error)
        log.error(
            "model_call_failed",
            provider=provider,
            model=model,
            status=status,
            error_type=type(error).__name__,
        )
        limited = status == 429
        code = ErrorCode.MODEL_LIMIT_REACHED if limited else ErrorCode.MODEL_UNAVAILABLE
        raise app_error(code) from error
    latency = round((time.monotonic() - started) * 1000)
    log.info(
        "model_call_done", provider=provider, model=model, latency_ms=latency, tokens=tokens
    )
    return reply, tokens


def _fake_vector(text: str, dimensions: int) -> list[float]:
    """Build the same vector for the same text every time."""
    seed = hashlib.sha256(text.encode()).digest()
    return [(seed[index % len(seed)] - 127.5) / 128 for index in range(dimensions)]


async def embed_texts(
    texts: Sequence[str],
    input_type: str,
    *,
    settings: Settings,
    http: httpx.AsyncClient,
    db: AsyncDatabase,
    limiter: dict,
) -> list[list[float]]:
    """Turn texts into vectors with Voyage, in one request.

    Send only public law text and search queries in statute language. Never send user text.

    Args:
        texts: The texts of one request.
        input_type: document for law text, query for searches.
        settings: The application settings.
        http: The shared HTTP client.
        db: The database, for the daily counter.
        limiter: The Voyage limiter.

    Returns:
        One vector for each text, in the same order.

    Raises:
        HTTPException: The service failed, or its reply does not match the request.
    """
    if settings.llm_mode == "fake":
        return [_fake_vector(text, settings.dense_dimensions) for text in texts]
    model = settings.dense_model
    body = {
        "input": list(texts),
        "model": model,
        "input_type": input_type,
        "output_dimension": settings.dense_dimensions,
    }
    headers = {"Authorization": f"Bearer {settings.voyage_api_key.get_secret_value()}"}

    async def send() -> tuple[dict, int]:
        call = await wait_turn(limiter, sum(map(estimate_tokens, texts)))
        await store.count_request(db, "voyage", model)
        url = f"{settings.voyage_base_url}/embeddings"
        response = await http.post(url, json=body, headers=headers)
        response.raise_for_status()
        reply = response.json()
        call[1] = reply.get("usage", {}).get("total_tokens", call[1])
        return reply, call[1]

    reply, tokens = await _call_model(settings, "voyage", model, send)
    await store.count_tokens(db, "voyage", model, tokens)
    items = sorted(reply.get("data", []), key=lambda item: item["index"])
    vectors = [item["embedding"] for item in items]
    if len(vectors) != len(texts) or any(len(v) != settings.dense_dimensions for v in vectors):
        log.error("model_reply_wrong", provider="voyage", model=model, vectors=len(vectors))
        raise app_error(ErrorCode.MODEL_UNAVAILABLE)
    return vectors


@lru_cache
def load_prompt(name: str) -> tuple[str, str]:
    """Read a prompt file once.

    Returns:
        The prompt and its version, which changes with every edit of the file.
    """
    text = (PROMPTS / f"{name}.md").read_text(encoding="utf-8")
    return text, hashlib.sha256(text.encode()).hexdigest()[:12]


def fill_prompt(name: str, values: dict[str, str]) -> str:
    """Put values into a prompt in one pass, so a value is never read as a placeholder."""
    return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], load_prompt(name)[0])


async def write_public_json(
    prompt_name: str,
    values: dict[str, str],
    schema: dict,
    *,
    settings: Settings,
    client: Client | None,
    db: AsyncDatabase,
    limiter: dict,
) -> dict:
    """Ask Gemini for JSON about public law text. Never send user text or facts.

    Args:
        prompt_name: The prompt file without its ending.
        values: The values for the placeholders.
        schema: The JSON schema of the reply.
        settings: The application settings.
        client: The Gemini client. Fake mode works without one.
        db: The database, for the daily counter.
        limiter: The Gemini limiter.

    Returns:
        The reply, or an empty dict when it is not a JSON object.

    Raises:
        HTTPException: The daily limit is reached or the service failed.
    """
    if settings.llm_mode == "fake":
        return json.loads((FIXTURES / f"{prompt_name}.json").read_text(encoding="utf-8"))
    if client is None:
        require_secret(settings.gemini_api_key, "GEMINI_API_KEY")
        raise app_error(ErrorCode.MODEL_UNAVAILABLE)
    model = settings.context_model
    prompt = fill_prompt(prompt_name, values)
    options = GenerateContentConfig(
        temperature=0, response_mime_type="application/json", response_json_schema=schema
    )

    async def send() -> tuple[object, int]:
        if await store.requests_today(db, "gemini", model) >= settings.gemini_rpd:
            raise app_error(ErrorCode.MODEL_LIMIT_REACHED)
        await wait_turn(limiter, estimate_tokens(prompt))
        await store.count_request(db, "gemini", model)
        reply = await client.aio.models.generate_content(
            model=model, contents=prompt, config=options
        )
        usage = reply.usage_metadata
        return reply, (usage and usage.total_token_count) or 0

    reply, tokens = await _call_model(settings, "gemini", model, send)
    await store.count_tokens(db, "gemini", model, tokens)
    try:
        data = json.loads(reply.text or "")
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        log.warning("model_reply_not_json", provider="gemini", model=model)
        return {}
    return data
