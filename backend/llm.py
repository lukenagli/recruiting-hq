"""The one place that builds models. Every Agent gets its model passed explicitly at run time.

Who pays for a request:
- a user who saved their own key (Claude, OpenAI, or their Yale class Portkey key): their key, always;
- otherwise the site owner's account: the course key through Portkey (MODEL_NAME only);
- anyone else: no model. They are asked to add their own key in Settings.
"""
from dataclasses import dataclass
from functools import lru_cache

from openai import AsyncOpenAI
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from . import config, db, user_keys


class NoModelError(Exception):
    """This account has no way to call a model yet."""


@dataclass
class Chosen:
    model: Model
    provider: str  # "anthropic" | "openai" | "portkey" | "course"
    settings: ModelSettings | None = None


def _portkey(key: str) -> AsyncOpenAI:
    return AsyncOpenAI(api_key=key, base_url=config.PORTKEY_BASE_URL, default_headers={"x-portkey-provider": "openai"})


@lru_cache(maxsize=1)
def get_model() -> OpenAIResponsesModel:
    """The course model through Portkey (the site owner's key)."""
    return OpenAIResponsesModel(config.MODEL_NAME, provider=OpenAIProvider(openai_client=_portkey(config.portkey_api_key())))


def model_for(user: dict) -> Chosen:
    own = user_keys.stored(user["id"])
    if own:
        provider, key = own
        if provider == "anthropic":
            # Opus 5.5 always thinks; leave room for that plus the answer.
            return Chosen(AnthropicModel(config.CLAUDE_MODEL, provider=AnthropicProvider(api_key=key)), "anthropic",
                          ModelSettings(max_tokens=16000))
        if provider == "portkey":
            return Chosen(OpenAIResponsesModel(config.MODEL_NAME, provider=OpenAIProvider(openai_client=_portkey(key))), "portkey")
        return Chosen(OpenAIResponsesModel(config.USER_OPENAI_MODEL, provider=OpenAIProvider(api_key=key)), "openai")
    if config.on_course_key(user.get("id") == db.owner_id(), user.get("email", "")):
        return Chosen(get_model(), "course")
    raise NoModelError("To use the AI features, add your Yale class key (Portkey), or your own Claude or OpenAI key, in Settings. Your usage is billed to your key.")


def usage_dict(usage) -> dict:
    """Token counts for the tokenomics log: input, cached input, output."""
    return {
        "input_tokens": usage.input_tokens or 0,
        "cached_input_tokens": usage.cache_read_tokens or 0,
        "output_tokens": usage.output_tokens or 0,
        "requests": getattr(usage, "requests", 0) or 0,
    }


def why(exc: Exception) -> str:
    """A model error in words a student can act on, to show in place of the exception's class name."""
    from pydantic_ai.exceptions import ModelHTTPError

    if isinstance(exc, ModelHTTPError):
        body = str(exc.body or "").lower()
        if exc.status_code in (401, 403):
            return "your AI key was turned down by the provider, so it may have expired: update it in Settings > AI"
        if exc.status_code == 402 or (exc.status_code == 429 and any(w in body for w in ("quota", "credit", "billing", "budget"))):
            return "your AI key is out of credit: add credit with the provider, or use another key in Settings > AI"
        if exc.status_code == 429:
            return "the AI provider is busy right now: try again in a minute"
        if exc.status_code >= 500:
            return "the AI provider had a temporary problem: try again in a minute"
        return f"the AI provider turned the request down (error {exc.status_code})"
    return type(exc).__name__
