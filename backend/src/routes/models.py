from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.domain.contract import RESOURCE
from src.enums import JudgementStatus, Role
from src.principal import current_user, require
from src.schemas.models import (
    IssueInput, JudgementDetail, JudgementItem, ModelDetail, ModelItem, RetestInput, RetestItem,
    RevalidateInput,
)
from src.services import judgements, models, revalidation, retests


router = APIRouter(tags=["Model versions and sign-off"])


@router.get("/models", response_model=list[ModelItem])
def list_models(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return models.list_versions(limit, offset)


@router.get("/models/active", response_model=ModelDetail)
def active_model(_user=Depends(current_user)):
    return models.active_version()


@router.get("/models/{version_id}", response_model=ModelDetail)
def model_detail(version_id: UUID, _user=Depends(current_user)):
    return models.version_detail(version_id)


@router.post("/runs/{run_id}/model", response_model=ModelItem, status_code=201)
def approve_model(run_id: UUID, user=Depends(require(Role.REVIEWER))):
    return models.approve(run_id, user["id"])


@router.put(f"/{RESOURCE}/{{dataset_id}}/retest/{{observation_id}}", response_model=dict)
def record_retest(
    dataset_id: UUID, observation_id: str, data: RetestInput,
    user=Depends(require(Role.REVIEWER)),
):
    return retests.record(dataset_id, observation_id, data.stable, user["id"])


@router.get(f"/{RESOURCE}/{{dataset_id}}/retest", response_model=list[RetestItem])
def list_retests(dataset_id: UUID, _user=Depends(current_user)):
    return retests.list_for(dataset_id)


@router.post("/models/revalidate", response_model=dict)
def revalidate(data: RevalidateInput, user=Depends(require(Role.REVIEWER))):
    return revalidation.revalidate(data.dataset_id, user["id"])


@router.post("/judgements", response_model=dict, status_code=201)
def issue_judgements(data: IssueInput, user=Depends(require(Role.ANALYST))):
    return judgements.issue(data.dataset_id, data.model_version_id, user["id"], data.retest_only)


@router.get("/judgements", response_model=list[JudgementItem])
def list_judgements(
    dataset_id: UUID | None = None,
    status: JudgementStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return judgements.list_items(dataset_id, status, limit, offset)


@router.get("/judgements/{item_id}", response_model=JudgementDetail)
def judgement_detail(item_id: UUID, _user=Depends(current_user)):
    return judgements.detail(item_id)


@router.post("/judgements/{item_id}/reissue", response_model=JudgementItem)
def reissue_judgement(item_id: UUID, user=Depends(require(Role.ANALYST))):
    return judgements.reissue(item_id, user["id"])


@router.post("/judgements/{item_id}/download", response_model=JudgementItem)
def download_judgement(item_id: UUID, user=Depends(current_user)):
    return judgements.download(item_id, user["id"])


@router.post("/judgements/{item_id}/sign", response_model=JudgementItem)
def sign_judgement(item_id: UUID, user=Depends(require(Role.REVIEWER))):
    return judgements.sign(item_id, user["id"])
