"""End-to-end model lifecycle: gate, takeover, re-validation, void/re-judge, sign-off."""
import numpy as np
import pytest

from src.domain import algorithm
from src.domain.contract import Parameters
from src.errors import Problem
from src.schemas.datasets import DatasetInput
from src.schemas.reviews import ReviewInput
from src.schemas.runs import RunInput
from src.services import compute, datasets, judgements, models, retests
from src.services import reviews as review_service
from src.services import runs


CENTRES = ((2.1, 0.12, -177), (5.8, 0.23, 64), (8.2, 0.39, -58))


def make_rows(seed, count, prefix="m", sd=0.2, sbr=0.016, phase_sd=6):
    rng = np.random.default_rng(seed)
    rows = []
    for index in range(count):
        centre = CENTRES[index % 3]
        rows.append({
            "id": f"{prefix}-{index:03d}",
            "rms_mm_s": float(rng.normal(centre[0], sd)),
            "sideband_ratio": float(np.clip(rng.normal(centre[1], sbr), 0.0, 1.0)),
            "phase_deg": float((rng.normal(centre[2], phase_sd) + 180) % 360 - 180),
        })
    return rows


def ingest(name, rows, actor=None):
    return datasets.ingest(DatasetInput(name=name, rows=rows), actor)


def run_batch(dataset, retest_ids, reviewer, analyst=None, approve_review=True):
    run = runs.submit(RunInput(dataset_id=dataset["id"], retest_ids=retest_ids), analyst, None)
    while compute.process_one():
        pass
    detail = runs.detail(run["id"])
    assert detail["state"] == "succeeded", detail["failure"]
    if approve_review:
        review_service.decide(detail["id"], reviewer,
                              ReviewInput(verdict="approve", note="gate and outputs checked"))
    return detail


def seed_retests(dataset, rows, stable, reviewer):
    for row in rows:
        retests.record(dataset["id"], row["id"], stable, reviewer)


def test_default_algorithm_output_matches_previous_release():
    from src.domain.fixture import sample_rows

    result = algorithm.evaluate(sample_rows(), Parameters())
    assert result["metrics"] == {"noise_fraction": 0.022222, "cluster_count": 3}
    assert len(result["records"]) == 180
    assert result["model"]["core_points"]


def test_stored_state_judges_fit_rows_identically():
    from src.domain.fixture import sample_rows

    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    replayed = {item["id"]: item for item in algorithm.judge(result["model"], rows)}
    for record in result["records"]:
        assert (replayed[record["id"]]["membership"] == "outlier") == (record["membership"] == "noise")


def test_retest_points_are_held_out_but_still_reported():
    rows = make_rows(1, 45)
    held = [row["id"] for row in rows[:8]]
    result = algorithm.evaluate(rows, Parameters(), held)
    assert result["diagnostics"]["hold_out"]["ids"] == sorted(held)
    assert len(result["records"]) == len(rows)
    assert all(record["review"] for record in result["records"] if record["id"] in held)
    assert result["model"]["holdout_ids"] == sorted(held)


def test_run_rejects_unknown_retest_points(users):
    dataset = ingest("unknown.csv", make_rows(2, 40), users["analyst"])
    with pytest.raises(Problem) as error:
        runs.submit(RunInput(dataset_id=dataset["id"], retest_ids=["nope"]), None, None)
    assert error.value.code == "retest_unknown"


def test_approval_requires_gate_and_review(users):
    rows = make_rows(3, 60)
    dataset = ingest("gate.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:10]]
    seed_retests(dataset, rows[:10], True, users["reviewer"])
    run = run_batch(dataset, retest, users["reviewer"], users["analyst"], approve_review=False)
    with pytest.raises(Problem) as error:
        models.approve(run["id"], users["reviewer"])
    assert error.value.code == "release_not_approved"

    review_service.decide(run["id"], users["reviewer"], ReviewInput(verdict="reject", note="boundaries unclear"))
    with pytest.raises(Problem) as error:
        models.approve(run["id"], users["reviewer"])
    assert error.value.code == "release_not_approved"


def test_first_model_bootstraps_and_candidate_must_beat_it(users):
    rows = make_rows(4, 90)
    dataset = ingest("first.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:15]]
    seed_retests(dataset, rows[:15], True, users["reviewer"])

    first = run_batch(dataset, retest, users["reviewer"], users["analyst"])
    v1 = models.approve(first["id"], users["reviewer"])
    assert v1["status"] == "active"
    assert v1["comparison"]["reason"] == "no_incumbent"
    assert models.active_version()["id"] == v1["id"]

    tie = run_batch(dataset, retest, users["reviewer"], users["analyst"])
    v2 = models.approve(tie["id"], users["reviewer"])
    assert v2["comparison"]["candidate_errors"] == v2["comparison"]["incumbent_errors"]
    assert v2["status"] == "candidate"
    assert v2["eligible"] is False
    assert models.active_version()["id"] == v1["id"]


def test_better_candidate_takes_over_and_voids_unsigned_documents(users):
    base = make_rows(5, 90)
    first_dataset = ingest("incumbent.csv", base, users["analyst"])
    retest = [row["id"] for row in base[:15]]
    seed_retests(first_dataset, base[:15], True, users["reviewer"])
    v1 = models.approve(run_batch(first_dataset, retest, users["reviewer"], users["analyst"])["id"], users["reviewer"])
    assert models.active_version()["id"] == v1["id"]

    issued = judgements.issue(first_dataset["id"], None, users["analyst"])
    assert issued["count"] == len(base) - 15
    signed_item = issued["items"][0]
    judgements.download(signed_item["id"], users["analyst"])
    signed = judgements.sign(signed_item["id"], users["reviewer"])

    # A new batch whose scaler differs; its retest points are judged correctly by the
    # candidate but partly wrong by the incumbent, so the candidate takes over.
    challenger_rows = make_rows(6, 90, prefix="c", sd=0.6, sbr=0.04, phase_sd=10)
    challenger_dataset = ingest("challenger.csv", challenger_rows, users["analyst"])
    challenger_retest = [row["id"] for row in challenger_rows[:15]]
    seed_retests(challenger_dataset, challenger_rows[:15], True, users["reviewer"])
    v2 = models.approve(run_batch(challenger_dataset, challenger_retest, users["reviewer"], users["analyst"])["id"],
                        users["reviewer"])
    assert v2["comparison"]["better"] is True
    assert v2["comparison"]["candidate_errors"] < v2["comparison"]["incumbent_errors"]
    assert v2["status"] == "active"
    assert models.active_version()["id"] == v2["id"]

    # Already-downloaded but unsigned documents are void; signed ones keep their model.
    listing = judgements.list_items(first_dataset["id"], None, 100, 0)
    by_id = {item["id"]: item for item in listing}
    assert by_id[signed_item["id"]]["status"] == "signed"
    unsigned = [item for item in listing if item["id"] != signed_item["id"]]
    assert unsigned and all(item["status"] == "voided" for item in unsigned)
    with pytest.raises(Problem) as error:
        judgements.download(unsigned[0]["id"], users["analyst"])
    assert error.value.code == "judgement_void"

    # Re-judge under the new model, then download and sign.
    reissued = judgements.reissue(unsigned[0]["id"], users["analyst"])
    assert reissued["model_version_id"] == v2["id"]
    assert reissued["replaces_id"] == unsigned[0]["id"]
    judgements.download(reissued["id"], users["analyst"])
    assert judgements.sign(reissued["id"], users["reviewer"])["status"] == "signed"

    # The signed document reads back with the model and verdict from its own issue time.
    reread = judgements.detail(signed_item["id"])
    assert reread["model_version_id"] == v1["id"]
    assert reread["judgement"] == signed["judgement"]


def test_retest_update_disqualifies_and_steps_down(users):
    rows = make_rows(7, 90)
    dataset = ingest("rollback.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    v1 = models.approve(run_batch(dataset, retest, users["reviewer"], users["analyst"])["id"], users["reviewer"])
    assert v1["status"] == "active"
    judgements.issue(dataset["id"], None, users["analyst"])

    # Both versions come from the same data, so v2 ties v1 and cannot take over; then the
    # upstream retest conclusion flips and v1 loses its only qualification.
    v2 = models.approve(run_batch(dataset, retest, users["reviewer"], users["analyst"])["id"], users["reviewer"])
    assert v2["status"] == "candidate"

    outcome = retests.record(dataset["id"], rows[0]["id"], False, users["reviewer"])
    assert outcome["revalidation"]["action"] == "suspended"
    assert outcome["revalidation"]["active_version_id"] is None
    assert all(not version["eligible"] for version in outcome["revalidation"]["versions"])
    with pytest.raises(Problem) as error:
        judgements.issue(dataset["id"], None, None)
    assert error.value.code == "no_qualified_model"
    listing = judgements.list_items(dataset["id"], None, 100, 0)
    assert all(item["status"] == "voided" for item in listing)

    # Flipping the conclusion back restores the qualification and resumes issuing.
    outcome = retests.record(dataset["id"], rows[0]["id"], True, users["reviewer"])
    assert outcome["revalidation"]["action"] == "resumed"
    assert outcome["revalidation"]["active_version_id"] == str(v1["id"])


def test_retest_update_rolls_back_to_newest_qualified(users):
    base = make_rows(8, 90)
    first_dataset = ingest("step1.csv", base, users["analyst"])
    retest = [row["id"] for row in base[:15]]
    seed_retests(first_dataset, base[:15], True, users["reviewer"])
    v1 = models.approve(run_batch(first_dataset, retest, users["reviewer"], users["analyst"])["id"], users["reviewer"])

    challenger = make_rows(9, 90, prefix="c", sd=0.6, sbr=0.04, phase_sd=10)
    challenger_dataset = ingest("step2.csv", challenger, users["analyst"])
    challenger_retest = [row["id"] for row in challenger[:15]]
    seed_retests(challenger_dataset, challenger[:15], True, users["reviewer"])
    v2 = models.approve(run_batch(challenger_dataset, challenger_retest, users["reviewer"], users["analyst"])["id"],
                        users["reviewer"])
    assert v2["status"] == "active"

    # Invalidate v2's baseline: remove all its retest conclusions. It cannot be verified
    # anymore, so the active model steps down to the newest still-qualified version.
    with __import__("src.database", fromlist=["pool"]).pool.connection() as conn:
        conn.execute("DELETE FROM retest_cases WHERE dataset_id=%s", (challenger_dataset["id"],))
    from src.services import revalidation
    result = revalidation.revalidate(None, users["reviewer"])
    assert result["action"] == "rolled_back"
    assert result["active_version_id"] == str(v1["id"])
    assert models.active_version()["id"] == v1["id"]


def test_no_qualified_version_stops_issuing(users):
    rows = make_rows(10, 90)
    dataset = ingest("lastone.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    v1 = models.approve(run_batch(dataset, retest, users["reviewer"], users["analyst"])["id"], users["reviewer"])
    assert v1["status"] == "active"

    with __import__("src.database", fromlist=["pool"]).pool.connection() as conn:
        conn.execute("DELETE FROM retest_cases WHERE dataset_id=%s", (dataset["id"],))
    from src.services import revalidation
    result = revalidation.revalidate(None, users["reviewer"])
    assert result["action"] == "suspended"
    assert result["active_version_id"] is None
    with pytest.raises(Problem) as error:
        judgements.issue(dataset["id"], None, None)
    assert error.value.code == "no_qualified_model"


def test_sign_requires_download_and_reads_original_model(users):
    rows = make_rows(11, 60)
    dataset = ingest("signflow.csv", rows, users["analyst"])
    retest = [row["id"] for row in rows[:12]]
    seed_retests(dataset, rows[:12], True, users["reviewer"])
    models.approve(run_batch(dataset, retest, users["reviewer"], users["analyst"])["id"], users["reviewer"])
    item = judgements.issue(dataset["id"], None, users["analyst"])["items"][0]

    with pytest.raises(Problem) as error:
        judgements.sign(item["id"], users["reviewer"])
    assert error.value.code == "not_downloaded"
    judgements.download(item["id"], users["analyst"])
    signed = judgements.sign(item["id"], users["reviewer"])
    assert signed["status"] == "signed"
    assert signed["signed_by"] == users["reviewer"]
    assert judgements.sign(item["id"], users["reviewer"])["signed_at"] == signed["signed_at"]
