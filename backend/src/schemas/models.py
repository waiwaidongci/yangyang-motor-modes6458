from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from src.enums import JudgementStatus, ModelStatus


class ModelItem(BaseModel):
    id: UUID
    version_no: int
    source_run_id: UUID
    dataset_id: UUID
    metrics: dict[str, Any]
    gate: dict[str, Any]
    comparison: dict[str, Any] | None
    incumbent_id: UUID | None
    status: ModelStatus
    eligible: bool
    activated_at: datetime | None
    created_at: datetime


class ModelDetail(ModelItem):
    parameters: dict[str, Any]
    state: dict[str, Any]


class JudgementItem(BaseModel):
    id: UUID
    dataset_id: UUID
    observation_id: str
    model_version_id: UUID
    judgement: dict[str, Any]
    status: JudgementStatus
    replaces_id: UUID | None
    created_at: datetime
    issued_at: datetime
    downloaded_at: datetime | None
    voided_at: datetime | None
    voided_reason: str | None
    signed_at: datetime | None
    signed_by: UUID | None


class JudgementDetail(JudgementItem):
    observation: dict[str, Any]


class RetestInput(BaseModel):
    stable: bool


class RetestItem(BaseModel):
    dataset_id: UUID
    observation_id: str
    stable: bool
    updated_by: UUID | None
    updated_at: datetime


class IssueInput(BaseModel):
    dataset_id: UUID
    model_version_id: UUID | None = Field(
        default=None, description="Optional guard: the issue fails if this is not the active version.")
    retest_only: bool = Field(
        default=False, description="Issue the batch's retest points instead of its held-out production rows.")


class RevalidateInput(BaseModel):
    dataset_id: UUID | None = None
