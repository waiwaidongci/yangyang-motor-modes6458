"""Re-validate model versions after upstream retest conclusions change."""
from src.database import pool
from src.domain import model_comparison
from src.locking import boundary_lock
from src.models import audit, datasets, judgements, models, retests


def _baseline(conn, version):
    """The retest set recorded when the version took over, with its current conclusions."""
    dataset = datasets.retrieve(conn, version["dataset_id"])
    baseline = version["comparison"] or {}
    ids = sorted(baseline.get("observation_ids") or [])
    expected = retests.expected(conn, dataset["id"])
    by_id = {row["id"]: row for row in dataset["rows"]}
    rows = [by_id[identifier] for identifier in ids if identifier in by_id and identifier in expected]
    complete = len(rows) == len(ids) and bool(ids)
    return rows, expected, complete


def _incumbent_state(conn, version):
    if version["incumbent_id"] is None:
        return None
    incumbent = models.retrieve(conn, version["incumbent_id"])
    return incumbent["state"] if incumbent else None


def _revalidate(conn, dataset_id, actor_id):
    boundary_lock(conn)
    changes = []
    for version in models.all_activated(conn):
        if dataset_id is not None and version["dataset_id"] != dataset_id:
            continue
        rows, expected, complete = _baseline(conn, version)
        baseline = version["comparison"] or {}
        incumbent = _incumbent_state(conn, version)
        if not complete:
            # The takeover baseline itself is no longer intact, so the qualification cannot
            # be re-established. Fail closed rather than keep an unverifiable model in force.
            comparison, eligible = baseline, False
        elif baseline.get("reason") == "no_incumbent":
            # The first model had no in-use model to beat. Its own recorded error count at
            # takeover is the control: re-scored on the same points with updated upstream
            # conclusions, it must not regress past what the reviewer approved.
            comparison = model_comparison.compare(version["state"], None, rows, expected)
            approved_errors = baseline.get("candidate_errors")
            comparison.update(reason="no_incumbent", better=False,
                              baseline_candidate_errors=approved_errors)
            eligible = approved_errors is not None and comparison["candidate_errors"] <= approved_errors
        elif incumbent is None:
            comparison, eligible = baseline, False
        else:
            comparison = model_comparison.compare(version["state"], incumbent, rows, expected)
            comparison["reason"] = ("fewer_errors" if comparison["better"]
                                    else "not_better_than_incumbent")
            eligible = comparison["better"]
        models.set_eligible(conn, version["id"], eligible, comparison)
        changes.append({"version_id": str(version["id"]), "version_no": version["version_no"],
                        "eligible": eligible, "comparison": comparison})

    active = models.active(conn, lock=True)
    action = "unchanged"
    if active is not None and not models.retrieve(conn, active["id"])["eligible"]:
        replacement = models.newest_eligible(conn, active["id"])
        models.retire(conn, active["id"])
        if replacement is not None:
            models.activate(conn, replacement["id"])
            judgements.void_unsigned_stale(conn, replacement["id"])
            action = "rolled_back"
        else:
            judgements.void_unsigned_stale(conn, None)
            action = "suspended"
        audit.record(conn, actor_id, f"model.{action}", active["id"],
                     {"replacement": str(replacement["id"]) if replacement else None})
    elif active is None:
        # Issuing was suspended; if a retest update restored a version, resume with the
        # most recent qualified one rather than waiting for a new approval.
        replacement = models.newest_eligible(conn, None)
        if replacement is not None:
            models.activate(conn, replacement["id"])
            judgements.void_unsigned_stale(conn, replacement["id"])
            action = "resumed"
            audit.record(conn, actor_id, "model.resumed", replacement["id"], {})
    current = models.active(conn)
    return {"action": action,
            "active_version_id": str(current["id"]) if current else None,
            "versions": changes}


def revalidate(dataset_id=None, actor_id=None):
    """Recompute eligibility after upstream retest conclusions change.

    Each version is re-scored on the exact retest set recorded when it took over, against
    the model it took over from (or its own approved score, for the first version). The
    active version steps down to the newest version that still qualifies; if none does,
    issuing is suspended and every unsigned document is voided.
    """
    with pool.connection() as conn:
        return _revalidate(conn, dataset_id, actor_id)
