"""Concurrency: a signature is one side or the other of a version change, never both.

The version switch takes the same PostgreSQL advisory boundary that sign-off takes, and
every sign transaction re-reads the model recorded on the document. These tests exercise
the ordering directly: sign-then-switch keeps the old model, switch-then-sign is refused.
"""
import threading

import pytest

from src.enums import JudgementStatus
from src.errors import Problem
from src.schemas.datasets import DatasetInput
from src.schemas.reviews import ReviewInput
from src.schemas.runs import RunInput
from src.services import compute, datasets, judgements, models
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


def bootstrap(users, seed, count=90, prefix="m", **spread):
    rows = make_rows(seed, count, prefix=prefix, **spread)
    dataset = ingest(f"{prefix}-{seed}.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:15]]
    seed_retests(dataset, rows[:15], True, users["reviewer"])
    version = models.approve(run_batch(dataset, retest, users["analyst"], users["reviewer"])["id"],
                             users["reviewer"])
    return dataset, rows, version


def test_sign_before_switch_keeps_original_model(users):
    first_dataset, first_rows, v1 = bootstrap(users, 21)
    issued = judgements.issue(first_dataset["id"], None, users["analyst"])
    item = issued["items"][0]
    judgements.download(item["id"], users["analyst"])

    # Sign first, then let a better model take over.
    signed = judgements.sign(item["id"], users["reviewer"])
    assert signed["status"] == JudgementStatus.SIGNED

    challenger_rows = make_rows(22, 90, prefix="c", sd=0.6, sbr=0.04, phase_sd=10)
    challenger_dataset = ingest("concurrent-c.csv", challenger_rows, users["analyst"])
    challenger_retest = [row["id"] for row in challenger_rows[:15]]
    seed_retests(challenger_dataset, challenger_rows[:15], True, users["reviewer"])
    v2 = models.approve(
        run_batch(challenger_dataset, challenger_retest, users["analyst"], users["reviewer"])["id"],
        users["reviewer"])
    assert v2["status"] == "active"

    reread = judgements.detail(item["id"])
    assert reread["status"] == JudgementStatus.SIGNED
    assert reread["model_version_id"] == v1["id"]
    assert reread["judgement"] == signed["judgement"]


def test_switch_before_sign_refuses_old_document(users):
    first_dataset, _, v1 = bootstrap(users, 22)
    issued = judgements.issue(first_dataset["id"], None, users["analyst"])
    stale = issued["items"][0]
    judgements.download(stale["id"], users["analyst"])

    challenger_rows = make_rows(23, 90, prefix="c", sd=0.6, sbr=0.04, phase_sd=10)
    challenger_dataset = ingest("switchfirst-c.csv", challenger_rows, users["analyst"])
    challenger_retest = [row["id"] for row in challenger_rows[:15]]
    seed_retests(challenger_dataset, challenger_rows[:15], True, users["reviewer"])
    models.approve(
        run_batch(challenger_dataset, challenger_retest, users["analyst"], users["reviewer"])["id"],
        users["reviewer"])

    with pytest.raises(Problem) as error:
        judgements.sign(stale["id"], users["reviewer"])
    assert error.value.code == "judgement_void"
    assert judgements.detail(stale["id"])["status"] == JudgementStatus.VOIDED

    # Re-judging under the new model produces a signable document linked to the old one.
    fresh = judgements.reissue(stale["id"], users["analyst"])
    assert fresh["replaces_id"] == stale["id"]
    judgements.download(fresh["id"], users["analyst"])
    assert judgements.sign(fresh["id"], users["reviewer"])["status"] == JudgementStatus.SIGNED


def test_concurrent_sign_and_switch_are_serialised(users):
    first_dataset, _, v1 = bootstrap(users, 25)
    issued = judgements.issue(first_dataset["id"], None, users["analyst"])
    item = issued["items"][0]
    judgements.download(item["id"], users["analyst"])

    challenger_rows = make_rows(26, 90, prefix="c", sd=0.6, sbr=0.04, phase_sd=10)
    challenger_dataset = ingest("race-c.csv", challenger_rows, users["analyst"])
    challenger_retest = [row["id"] for row in challenger_rows[:15]]
    seed_retests(challenger_dataset, challenger_rows[:15], True, users["reviewer"])
    challenger_run = run_batch(challenger_dataset, challenger_retest, users["analyst"], users["reviewer"])

    outcomes = {}
    barrier = threading.Barrier(2)

    def sign_side():
        barrier.wait()
        try:
            outcomes["sign"] = ("ok", judgements.sign(item["id"], users["reviewer"])["status"])
        except Problem as error:
            outcomes["sign"] = ("error", error.code)

    def switch_side():
        barrier.wait()
        outcomes["switch"] = ("ok", models.approve(challenger_run["id"], users["reviewer"])["status"])

    threads = [threading.Thread(target=sign_side), threading.Thread(target=switch_side)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)

    assert outcomes["switch"] == ("ok", "active")
    status, value = outcomes["sign"]
    final = judgements.detail(item["id"])
    # Exactly one of two consistent worlds: either the signature won the race and the
    # document carries the old model, or the switch won and the old document is void.
    if status == "ok":
        assert value == JudgementStatus.SIGNED
        assert final["status"] == JudgementStatus.SIGNED
        assert final["model_version_id"] == v1["id"]
    else:
        assert value in {"judgement_void", "judgement_stale"}
        assert final["status"] == JudgementStatus.VOIDED
        assert final["model_version_id"] == v1["id"]
