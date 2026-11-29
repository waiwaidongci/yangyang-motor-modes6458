"""Extra edge cases around version changes, retest baselines, and document history."""
import numpy as np
import pytest

from src.database import pool
from src.enums import JudgementStatus
from src.errors import Problem
from src.schemas.datasets import DatasetInput
from src.schemas.reviews import ReviewInput
from src.schemas.runs import RunInput
from src.services import compute, datasets, judgements, models, revalidation
from src.services import reviews as review_service
from src.services import runs
from tests.test_lifecycle import make_rows, seed_retests


def ingest(name, rows, actor):
    return datasets.ingest(DatasetInput(name=name, rows=rows), actor)


def run_batch(dataset, retest_ids, analyst, reviewer):
    run = runs.submit(RunInput(dataset_id=dataset["id"], retest_ids=retest_ids), analyst, None)
    while compute.process_one():
        pass
    detail = runs.detail(run["id"])
    assert detail["state"] == "succeeded", detail["failure"]
    review_service.decide(detail["id"], reviewer,
                          ReviewInput(verdict="approve", note="gate and outputs checked"))
    return detail


def test_candidate_rejected_when_retest_conclusions_missing(users):
    rows = make_rows(41, 40)
    dataset = ingest("missing.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:10]]
    seed_retests(dataset, rows[:10], True, users["reviewer"])
    run = run_batch(dataset, retest, users["analyst"], users["reviewer"])
    with pool.connection() as conn:
        conn.execute("DELETE FROM retest_cases WHERE observation_id=%s", (rows[0]["id"],))
    with pytest.raises(Problem) as error:
        models.approve(run["id"], users["reviewer"])
    assert error.value.code == "retest_mismatch"


def test_approval_requires_successful_gate(users):
    # A dense blob plus a long sparse tail: the blob is one mode and the tail is all noise,
    # so noise_fraction exceeds the 0.22 gate while every row stays inside the input ranges.
    rng = np.random.default_rng(42)
    rows = [
        {"id": f"g-{index:03d}",
         "rms_mm_s": float(rng.uniform(6.0, 14.0)),
         "sideband_ratio": float(rng.uniform(0.0, 1.0)),
         "phase_deg": float(rng.uniform(-180.0, 180.0))}
        for index in range(60)
    ]
    rows[:6] = [{"id": f"g-{index:03d}", "rms_mm_s": 6.0, "sideband_ratio": 0.3, "phase_deg": 10.0}
                for index in range(6)]
    dataset = ingest("failed-gate.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:10]]
    seed_retests(dataset, rows[:10], True, users["reviewer"])
    run = runs.submit(RunInput(dataset_id=dataset["id"], retest_ids=retest), users["analyst"], None)
    while compute.process_one():
        pass
    detail = runs.detail(run["id"])
    assert detail["state"] == "succeeded"
    assert detail["report"]["handoff"]["eligible"] is False
    # A failed gate cannot even be approved at review, and therefore never becomes a model.
    with pytest.raises(Problem) as review_error:
        review_service.decide(run["id"], users["reviewer"],
                              ReviewInput(verdict="approve", note="gate and outputs checked"))
    assert review_error.value.code == "gate_not_met"
    with pytest.raises(Problem) as approval_error:
        models.approve(run["id"], users["reviewer"])
    assert approval_error.value.code == "release_not_approved"


def test_same_run_approval_is_idempotent(users):
    rows = make_rows(43, 60)
    dataset = ingest("idempotent.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    run = run_batch(dataset, retest, users["analyst"], users["reviewer"])
    first = models.approve(run["id"], users["reviewer"])
    second = models.approve(run["id"], users["reviewer"])
    assert first["id"] == second["id"]
    with pool.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM model_versions").fetchone()["n"] == 1


def test_signature_is_final_against_reissue(users):
    rows = make_rows(44, 60)
    dataset = ingest("final.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    models.approve(run_batch(dataset, retest, users["analyst"], users["reviewer"])["id"],
                   users["reviewer"])
    item = judgements.issue(dataset["id"], None, users["analyst"])["items"][0]
    judgements.download(item["id"], users["analyst"])
    assert judgements.sign(item["id"], users["reviewer"])["status"] == JudgementStatus.SIGNED
    with pytest.raises(Problem) as error:
        judgements.reissue(item["id"], users["analyst"])
    assert error.value.code == "judgement_signed"


def test_rollback_reissues_under_restored_version(users):
    base = make_rows(41, 90)
    first_dataset = ingest("restore-1.csv", base, users["analyst"])
    retest = [row["id"] for row in base[:15]]
    seed_retests(first_dataset, base[:15], True, users["reviewer"])
    v1 = models.approve(run_batch(first_dataset, retest, users["analyst"], users["reviewer"])["id"],
                        users["reviewer"])
    item = judgements.issue(first_dataset["id"], None, users["analyst"])["items"][0]
    judgements.download(item["id"], users["analyst"])

    challenger_rows = make_rows(61, 90, prefix="c", sd=0.6, sbr=0.04, phase_sd=10)
    challenger_dataset = ingest("restore-2.csv", challenger_rows, users["analyst"])
    challenger_retest = [row["id"] for row in challenger_rows[:15]]
    seed_retests(challenger_dataset, challenger_rows[:15], True, users["reviewer"])
    v2 = models.approve(
        run_batch(challenger_dataset, challenger_retest, users["analyst"], users["reviewer"])["id"],
        users["reviewer"])
    assert v2["id"] != v1["id"]
    assert judgements.detail(item["id"])["status"] == JudgementStatus.VOIDED

    # Remove the challenger's retest conclusions: it can no longer be verified, so the
    # active model steps back to v1. The document voided by the switch is re-judged under v1.
    with pool.connection() as conn:
        conn.execute("DELETE FROM retest_cases WHERE dataset_id=%s", (challenger_dataset["id"],))
    outcome = revalidation.revalidate(None, users["reviewer"])
    assert outcome["action"] == "rolled_back"
    assert models.active_version()["id"] == v1["id"]

    restored = judgements.reissue(item["id"], users["analyst"])
    assert restored["model_version_id"] == v1["id"]
    assert restored["replaces_id"] == item["id"]
    judgements.download(restored["id"], users["analyst"])
    assert judgements.sign(restored["id"], users["reviewer"])["status"] == JudgementStatus.SIGNED


def test_listing_exposes_only_active_and_history(users):
    rows = make_rows(47, 60)
    dataset = ingest("listing.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    version = models.approve(run_batch(dataset, retest, users["analyst"], users["reviewer"])["id"],
                             users["reviewer"])
    versions = models.list_versions(50, 0)
    assert [item["id"] for item in versions] == [version["id"]]
    assert versions[0]["status"] == "active"
    detail = models.version_detail(version["id"])
    assert detail["parameters"] == {"epsilon": 0.55}
    assert detail["state"]["holdout_ids"] == sorted(retest)


def test_reissue_returns_existing_live_document(users):
    rows = make_rows(48, 60)
    dataset = ingest("live.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    models.approve(run_batch(dataset, retest, users["analyst"], users["reviewer"])["id"],
                   users["reviewer"])
    first_issue = judgements.issue(dataset["id"], None, users["analyst"])
    second_issue = judgements.issue(dataset["id"], None, users["analyst"])
    assert [item["id"] for item in first_issue["items"]] == [item["id"] for item in second_issue["items"]]
