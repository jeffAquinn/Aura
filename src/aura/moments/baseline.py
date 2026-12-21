"""Session-only measurements. Keep no transcript, audio or speaker identity."""

from collections import defaultdict, deque
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Delivery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    pause: float = Field(ge=0, le=120)
    pitch: float = Field(ge=0, le=10)
    energy: float = Field(ge=0, le=100)
    rate: float = Field(ge=0, le=30)
    fillers: float = Field(ge=0, le=1)


class InputMode(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["typed", "dictated", "edited"] = "typed"
    delivery: Delivery | None = None


class Baselines:
    def __init__(self):
        self.samples = defaultdict(lambda: deque(maxlen=24))

    def observe(self, mode, context, words, punctuation, delivery):
        # Conservative experimental hints. Never sufficient for acknowledgment.
        history = self.samples[(mode, context)]
        changed = set()
        if len(history) >= 5:
            if words * 2 < median(x[0] for x in history) and punctuation > median(x[1] for x in history):
                changed.add("cadence")
            audio = [x[2] for x in history if x[2] is not None]
            if delivery and len(audio) >= 5:

                def typical(name):
                    return median(getattr(x, name) for x in audio)

                if (
                    sum(
                        (
                            delivery.pause > typical("pause") + 0.5,
                            delivery.pitch > typical("pitch") + 0.2,
                            delivery.energy > typical("energy") + 6,
                            abs(delivery.rate - typical("rate")) > typical("rate") * 0.4,
                            delivery.fillers < typical("fillers") / 2,
                        )
                    )
                    >= 2
                ):
                    changed.add("delivery")
        history.append((words, punctuation, delivery))
        return changed
