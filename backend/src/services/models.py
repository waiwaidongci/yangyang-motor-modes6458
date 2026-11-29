"""Read model versions and approve a run into one, switching over only when it wins."""
from src.database import pool
from src.domain import model_comparison
from src.enums import Verdict
from src.errors import Problem
from src.locking import boundary_lock
from src.models import audit, datasets, judgements, models, retests, reviews, runs


def rows_for(dataset, ids):
    by_id = {row["id"]: row for row in dataset["rows"]}
    return [by_id[identifier] for identifier in ids if identifier in by_id]


def compare_with_incumbent(conn, state, dataset, expected, incumbent):
    """Score both models only on the points this run held out and upstream has conclusions for."""
    ids = sorted(set(state.get("holdout_ids") or []) & set(expected))
    rows = rows_for(dataset, ids)
    if not rows:
        raise Problem(409, "no_retest_points", "The candidate batch has no upstream retest conclusions.")
    result = model_comparison.compare(state, incumbent["state"] if incumbent else None, rows, expected)
    if incumbent is None:
        result.update(reason="no_incumbent", better=False)
    else:
        result["reason"] = "fewer_errors" if result["better"] else "not_better_than_incumbent"
    return result


def approve(run_id, actor_id):
    """Register an approved run as a candidate; activate it only if it beats the incumbent.

    The whole decision runs under the version-switch boundary: the incumbent is read with a
    row lock, retired, and the candidate activated in one transaction.
    """
    with pool.connection() as conn:
        boundary_lock(conn)
        run = runs.retrieve(conn, run_id, lock=True)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        review = reviews.retrieve(conn, run_id)
        if review is None or review["verdict"] != Verdict.APPROVE:
            raise Problem(409, "release_not_approved", "Model approval requires reviewer approval.")
        existing = models.by_source_run(conn, run_id)
        if existing is not None:
            return existing
        if not run["report"]["handoff"]["eligible"]:
            raise Problem(409, "gate_not_met", "The reported value did not meet the handoff rule.")
        state = run["report"].get("model") or {}
        if not state.get("core_points"):
            raise Problem(409, "model_state_missing", "This run did not persist an approved model state.")
        dataset = datasets.retrieve(conn, run["dataset_id"])
        expected = retests.expected(conn, dataset["id"])
        held = set(state.get("holdout_ids") or [])
        if not held or not held <= set(expected):
            raise Problem(409, "retest_mismatch",
                          "Every retest point held out for this model needs an upstream conclusion.")
        incumbent = models.active(conn, lock=True)
        if incumbent is None:
            # Nothing governs new sweeps (first deployment, or issuing was suspended after a
            # disqualification). A candidate is still scored against the most recent model
            # of record so "fewer errors to take over" keeps its meaning across suspensions.
            incumbent = models.most_recent_activated(conn)
        comparison = compare_with_incumbent(conn, state, dataset, expected, incumbent)
        created = models.create(conn, run, state, run["report"]["handoff"], comparison,
                                incumbent["id"] if incumbent else None)
        if comparison["better"]:
            if incumbent is not None and incumbent["status"] == "active":
                models.retire(conn, incumbent["id"])
            models.activate(conn, created["id"])
            voided = judgements.void_unsigned_stale(conn, created["id"])
            audit.record(conn, actor_id, "model.activated", created["id"],
                         {"run_id": str(run_id), "version_no": created["version_no"],
                          "incumbent": str(incumbent["id"]) if incumbent else None,
                          "comparison": comparison, "voided_judgements": len(voided)})
        elif incumbent is None:
            # Genuinely first deployment: there is no baseline at all, so the approved
            # candidate bootstraps as a provisional model of record.
            models.activate(conn, created["id"])
            voided = judgements.void_unsigned_stale(conn, created["id"])
            audit.record(conn, actor_id, "model.activated", created["id"],
                         {"run_id": str(run_id), "version_no": created["version_no"],
                          "incumbent": None, "comparison": comparison,
                          "provisional": True, "voided_judgements": len(voided)})
        else:
            audit.record(conn, actor_id, "model.registered", created["id"],
                         {"run_id": str(run_id), "version_no": created["version_no"],
                          "incumbent": str(incumbent["id"]), "comparison": comparison})
        return models.retrieve(conn, created["id"])


def list_versions(limit, offset):
    with pool.connection() as conn:
        return models.latest(conn, limit, offset)


def active_version():
    with pool.connection() as conn:
        version = models.active(conn)
    if version is None:
        raise Problem(409, "no_qualified_model", "No qualified model is in force; issuing is suspended.")
    return version


def version_detail(version_id):
    with pool.connection() as conn:
        version = models.retrieve(conn, version_id)
    if version is None:
        raise Problem(404, "model_missing", "Model version was not found.")
    return version
