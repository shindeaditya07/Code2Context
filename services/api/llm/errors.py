"""LLM layer errors. A provider error never becomes a finding: it fails the agent run
(AGENTS.md section 4.5)."""


class LLMError(Exception):
    """Base class for every error raised by the LLM layer."""


class TransientProviderError(LLMError):
    """429, 5xx, timeout or transport failure: safe to retry with backoff."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class PermanentProviderError(LLMError):
    """Any other provider failure (bad request, auth, blocked content): never retried."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class CircuitOpenError(LLMError):
    """The breaker is open after repeated transient failures; the call was not attempted."""


class StructuredOutputError(LLMError):
    """The model's output did not match the schema after the single allowed retry."""


class EgressRefusedError(LLMError):
    """A hosted provider was requested while EGRESS_MODE=none (BR-SEC-03)."""
