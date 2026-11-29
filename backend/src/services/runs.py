from src.cache import wake_worker
from src.database import pool
from src.domain.algorithm import MINIMUM_CORE_POINTS
from src.errors import Problem
from src.models import audit, datasets, runs


def submit(data, actor_id, key):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        known = {row["id"] for row in dataset["rows"]}
        unknown = sorted(set(data.retest_ids) - known)
        if unknown:
            raise Problem(422, "retest_unknown", f"Retest points are not in this batch: {', '.join(unknown[:5])}.")
        if len(set(data.retest_ids)) != len(data.retest_ids):
            raise Problem(422, "retest_duplicate", "Retest points must be unique.")
        if len(known - set(data.retest_ids)) < MINIMUM_CORE_POINTS:
            raise Problem(422, "retest_exhaustive",
                          f"Hold out retest points only; at least {MINIMUM_CORE_POINTS} rows must remain to fit.")
        run, created = runs.enqueue(conn, data, actor_id, key)
        if (run["dataset_id"] != data.dataset_id or run["parameters"] != data.parameters.model_dump()
                or sorted(run["retest_ids"]) != sorted(data.retest_ids)):
            raise Problem(409, "request_key_conflict", "Use a different idempotency key for this run.")
        if created:
            audit.record(conn, actor_id, "run.queued", run["id"],
                         {"dataset_id": str(data.dataset_id), "retest_points": len(data.retest_ids)})
    if created:
        wake_worker()
    return run


def detail(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    return run


def list_runs(state, limit, offset):
    with pool.connection() as conn:
        return runs.latest(conn, state.value if state else None, limit, offset)
