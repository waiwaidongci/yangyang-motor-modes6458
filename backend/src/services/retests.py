"""Upstream retest conclusions: the ground truth the model comparison is scored against."""
from src.database import pool
from src.errors import Problem
from src.locking import boundary_lock
from src.models import audit, datasets, retests
from src.services import revalidation


def record(dataset_id, observation_id, stable, actor_id):
    """Record or update one upstream retest conclusion, then re-check model eligibility.

    Conclusions are upstream truth; changing one can disqualify the model approved against
    it, so eligibility is recomputed while the version boundary is still held.
    """
    with pool.connection() as conn:
        boundary_lock(conn)
        dataset = datasets.retrieve(conn, dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        if not any(row["id"] == observation_id for row in dataset["rows"]):
            raise Problem(404, "observation_missing", "Observation is not part of this batch.")
        item = retests.upsert(conn, dataset_id, observation_id, stable, actor_id)
        audit.record(conn, actor_id, "retest.recorded", dataset_id,
                     {"observation_id": observation_id, "stable": stable})
        result = revalidation._revalidate(conn, dataset_id, actor_id)
    return {**item, "revalidation": result}


def list_for(dataset_id):
    with pool.connection() as conn:
        return retests.for_dataset(conn, dataset_id)
