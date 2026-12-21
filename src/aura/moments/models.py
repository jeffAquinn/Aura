from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Kind = Literal["awe-ha", "breakthrough"]
Identifier = Annotated[str, Field(pattern=r"^MOM-[a-f0-9]{32}$")]


def plain(value: str) -> str:
    if not value.strip() or not value.isprintable():
        raise ValueError("Use a single line of plain text.")
    return value.strip()


Text = Annotated[str, Field(min_length=1, max_length=1000), AfterValidator(plain)]


class Moment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    id: Identifier = Field(default_factory=lambda: f"MOM-{uuid4().hex}")
    kind: Kind
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: Literal["local review", "chat", "plan"] = "local review"
    actor: Literal["user", "aura"] = "user"
    evidence_refs: tuple[Text, ...] = ()
    previous_state: Text
    proposed_change: Text
    validation: Literal["unconfirmed", "acknowledged", "inconclusive", "verified"] = "unconfirmed"
    retention: Literal["temporary", "approved"] = "temporary"
    revision: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def consistent(self):
        expected = "acknowledged" if self.kind == "awe-ha" else "inconclusive"
        if self.source == "plan":
            if self.kind != "breakthrough" or self.actor != "aura" or len(self.evidence_refs) < 3:
                raise ValueError("Missing plan evidence")
            expected = "verified"
        if self.validation != expected and (self.validation != "unconfirmed" or self.retention == "approved"):
            raise ValueError("Invalid validation for this Moment.")
        return self

    def advance(self, **changes):
        return Moment.model_validate({**self.model_dump(), **changes, "revision": self.revision + 1})
