"""Builds the client stack from Settings and enforces the egress rule (BR-SEC-03).

Stack, outermost first: masking -> recording -> resilience -> provider.
"""

from uuid import UUID

from services.api.settings import Settings

from .errors import EgressRefusedError, PermanentProviderError
from .gemini import GeminiClient
from .guard import MaskingLLMClient, OnMasked
from .pricing import PriceSchedule
from .recording import CallRecorder, RecordingLLMClient
from .resilience import CircuitBreaker, ResilientLLMClient, RetryPolicy
from .types import LLMClient

HOSTED_PROVIDERS = frozenset({"gemini"})


def check_egress(settings: Settings) -> None:
    """Refuse hosted providers when EGRESS_MODE=none. Call at startup (BR-SEC-03)."""
    if settings.egress_mode == "none":
        hosted = {
            p for p in (settings.llm_provider, settings.embed_provider) if p in HOSTED_PROVIDERS
        }
        if hosted:
            raise EgressRefusedError(f"EGRESS_MODE=none refuses hosted providers: {sorted(hosted)}")


def chat_prices(settings: Settings) -> PriceSchedule:
    return PriceSchedule(
        input_inr_per_1m=settings.llm_input_price_inr_per_1m,
        output_inr_per_1m=settings.llm_output_price_inr_per_1m,
    )


def embed_prices(settings: Settings) -> PriceSchedule:
    return PriceSchedule(input_inr_per_1m=settings.embed_price_inr_per_1m, output_inr_per_1m=0)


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
    if settings.llm_provider != "gemini" or settings.embed_provider != "gemini":
        raise PermanentProviderError("only the gemini provider is implemented (ADR 0003)")
    if settings.llm_api_key is None:
        raise PermanentProviderError("LLM_API_KEY is required for the gemini provider")
    provider = GeminiClient(
        api_key=settings.llm_api_key.get_secret_value(),
        model=settings.llm_model,
        embed_model=settings.embed_model,
        embed_dimensions=settings.embed_dimensions,
        timeout_s=settings.llm_timeout_seconds,
    )
    resilient = ResilientLLMClient(
        provider,
        policy=RetryPolicy(call_timeout_s=settings.llm_timeout_seconds),
        breaker=breaker or CircuitBreaker(),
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
