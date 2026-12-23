"""The agent's final structured result. Findings are not in it: they are written through
`create_finding` only (invariant 2). Coverage numbers are not in it either: the system computes
them, so the model cannot overstate them."""

from pydantic import BaseModel, ConfigDict, Field


class BusinessRulesResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1)
    not_examined: list[str]  # areas the agent did not look at, each with the reason
