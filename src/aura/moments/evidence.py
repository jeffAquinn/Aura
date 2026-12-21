"""Inputs for a trusted plan observer. References identify checks, never commands."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from aura.moments.models import Text

Revision = Annotated[int, Field(ge=1)]


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    plan_id: Text
    conditions: Text  # comparable environment and workload reference
    revision: Revision


class Check(Evidence):
    reference: Text
    criterion: Text  # stable identity of the full normalized check, not its list position
    kind: Literal["file_exists", "contains", "count_at_least", "python", "judged", "tool_ok"]
    status: Literal["passed", "failed", "unproven"]


class Prediction(Evidence):
    """Recorded before the next observation. The expected outcome is this exact check passing."""

    target: Text
    pivot_ref: Text
    previous_approach: Text
    next_approach: Text
    essential: frozenset[Text]
