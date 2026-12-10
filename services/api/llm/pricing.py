"""Prices live in config, never in code (AGENTS.md section 3). Money is Decimal INR."""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from .types import TokenUsage

_MILLION = Decimal(1_000_000)


class PriceSchedule(BaseModel):
    """INR per one million tokens."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    input_inr_per_1m: Decimal = Field(ge=0)
    output_inr_per_1m: Decimal = Field(ge=0)

    @property
    def is_zero(self) -> bool:
        return self.input_inr_per_1m == 0 and self.output_inr_per_1m == 0

    def cost_inr(self, usage: TokenUsage) -> Decimal:
        return (
            usage.input_tokens * self.input_inr_per_1m
            + usage.output_tokens * self.output_inr_per_1m
        ) / _MILLION
