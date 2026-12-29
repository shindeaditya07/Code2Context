"""Builds the client stack from Settings and enforces the egress rule (BR-SEC-03).

Stack, outermost first: masking -> recording -> resilience -> provider.
"""

import ipaddress
from urllib.parse import urlparse
from uuid import UUID

from services.api.settings import Settings

from .errors import EgressRefusedError, PermanentProviderError
from .gemini import GeminiClient
from .guard import MaskingLLMClient, OnMasked
from .openai_compat import OpenAICompatClient
from .pricing import PriceSchedule
from .recording import CallRecorder, RecordingLLMClient
from .resilience import CircuitBreaker, ResilientLLMClient, RetryPolicy
from .types import LLMClient

PROVIDERS = frozenset({"gemini", "openai_compat"})


def is_local_url(url: str | None) -> bool:
    """True for loopback, private-range and host.docker.internal addresses (no egress)."""
    host = urlparse(url or "").hostname
    if host is None:
        return False
    if host in {"localhost", "host.docker.internal"}:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def _hosted(provider: str, base_url: str | None) -> bool:
    # BR-SEC-03: gemini is always hosted; an OpenAI-compatible server is hosted unless local.
    return provider == "gemini" or (provider == "openai_compat" and not is_local_url(base_url))


def check_egress(settings: Settings) -> None:
    """Refuse hosted providers when EGRESS_MODE=none. Call at startup (BR-SEC-03)."""
    if settings.egress_mode == "none":
        hosted = {
            p
            for p, url in (
                (settings.llm_provider, settings.llm_base_url),
                (settings.embed_provider, settings.embed_base_url),
            )
            if _hosted(p, url)
        }
        if hosted:
            raise EgressRefusedError(f"EGRESS_MODE=none refuses hosted providers: {sorted(hosted)}")


class SplitLLMClient:
    """Chat from one provider, embeddings from another (e.g. Gemini chat, local embeddings)."""

    def __init__(self, chat: LLMClient, embed: LLMClient) -> None:
        self.chat = chat.chat
        self.embed = embed.embed


def _provider(settings: Settings, role: str) -> LLMClient:
    name = settings.llm_provider if role == "chat" else settings.embed_provider
    base_url = settings.llm_base_url if role == "chat" else settings.embed_base_url
    key = settings.llm_api_key
    if role == "embed" and settings.embed_api_key is not None:
        key = settings.embed_api_key
    if name not in PROVIDERS:
        raise PermanentProviderError("only gemini and openai_compat are implemented (ADR 0003)")
    secret = key.get_secret_value() if key is not None else None
    if name == "gemini":
        if secret is None:
            raise PermanentProviderError("LLM_API_KEY is required for the gemini provider")
        return GeminiClient(
            api_key=secret,
            model=settings.llm_model,
            embed_model=settings.embed_model,
            embed_dimensions=settings.embed_dimensions,
            timeout_s=settings.llm_timeout_seconds,
        )
    if not base_url:
        raise PermanentProviderError(
            f"{'LLM' if role == 'chat' else 'EMBED'}_BASE_URL is required for openai_compat"
        )
    return OpenAICompatClient(
        base_url=base_url,
        model=settings.llm_model,
        embed_model=settings.embed_model,
        embed_dimensions=settings.embed_dimensions,
        api_key=secret,
        timeout_s=settings.llm_timeout_seconds,
    )


def chat_prices(settings: Settings) -> PriceSchedule:
    return PriceSchedule(
        input_inr_per_1m=settings.llm_input_price_inr_per_1m,
        output_inr_per_1m=settings.llm_output_price_inr_per_1m,
    )


def embed_prices(settings: Settings) -> PriceSchedule:
    return PriceSchedule(input_inr_per_1m=settings.embed_price_inr_per_1m, output_inr_per_1m=0)


def retry_policy(settings: Settings) -> RetryPolicy:
    return RetryPolicy(
        max_attempts=settings.llm_max_attempts,
        base_delay_s=settings.llm_retry_base_delay_seconds,
        max_delay_s=settings.llm_retry_max_delay_seconds,
        call_timeout_s=settings.llm_timeout_seconds,
    )


def circuit_breaker(settings: Settings) -> CircuitBreaker:
    """The breaker is for a sustained outage across calls; it must not trip inside one call's own
    retries, so its threshold stays above the attempts per call."""
    return CircuitBreaker(failure_threshold=max(5, settings.llm_max_attempts + 1))


def build_llm_client(
    settings: Settings,
    *,
    recorder: CallRecorder,
    project_id: UUID,
    agent_run_id: UUID | None,
    breaker: CircuitBreaker | None = None,
    on_masked: OnMasked | None = None,
) -> LLMClient:
    check_egress(settings)
    provider: LLMClient = SplitLLMClient(_provider(settings, "chat"), _provider(settings, "embed"))
    resilient = ResilientLLMClient(
        provider,
        policy=retry_policy(settings),
        breaker=breaker or circuit_breaker(settings),
    )
    recording = RecordingLLMClient(
        resilient,
        recorder,
        project_id=project_id,
        agent_run_id=agent_run_id,
        chat_prices=chat_prices(settings),
        embed_prices=embed_prices(settings),
        chat_model=settings.llm_model,
        embed_model=settings.embed_model,
    )
    return MaskingLLMClient(recording, on_masked)
