from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.contract import Parameters
from src.enums import RunState


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: UUID
    parameters: Parameters = Parameters()
    retest_ids: list[str] = Field(default_factory=list, max_length=500,
                                  description="Observation IDs to hold out and score the model on.")


class RunItem(BaseModel):
    id: UUID
    dataset_id: UUID
    state: RunState
    parameters: Parameters
    retest_ids: list[str]
    attempts: int
    created_at: datetime
    finished_at: datetime | None
    failure: str | None


class RunDetail(RunItem):
    report: dict[str, Any] | None
