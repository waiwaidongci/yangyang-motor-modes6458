"""Sign-off is serialised against model changes: download, then sign the same document."""
from src.database import pool
from src.domain import algorithm
from src.enums import JudgementStatus, ModelStatus
from src.errors import Problem
from src.locking import boundary_lock
from src.models import audit, datasets, judgements, models


def issue(dataset_id, model_version_id=None, actor_id=None, retest_only=False):
    """Judge a batch's non-retest observations under the active model and issue them.

    ``retest_only`` addresses the retest points for the up-front copy that reviewers score
    against; by default those points are held out and not issued.
    """
    with pool.connection() as conn:
        boundary_lock(conn)
        version = models.active(conn, lock=True)
        if version is None:
            raise Problem(409, "no_qualified_model",
                          "No qualified model is in force; issuing is suspended.")
        if model_version_id is not None and model_version_id != version["id"]:
            raise Problem(409, "model_changed", "The named model is no longer in force.")
        dataset = datasets.retrieve(conn, dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        # The retest points are the ones this model function held out of its fit. They are
        # the model's reference set, so they are never issued as production judgements.
        held = set(version["state"].get("holdout_ids") or [])
        if retest_only:
            rows = [row for row in dataset["rows"] if row["id"] in held]
            if not rows:
                raise Problem(409, "nothing_to_issue", "This model held out no retest points from this batch.")
        else:
            rows = [row for row in dataset["rows"] if row["id"] not in held]
            if not rows:
                raise Problem(409, "nothing_to_issue", "Every observation in this batch is a retest point.")
        verdicts = algorithm.judge(version["state"], rows)
        issued = judgements.issue(conn, dataset_id, version["id"], rows, verdicts)
        audit.record(conn, actor_id, "judgement.issued", dataset_id,
                     {"model_version_id": str(version["id"]), "count": len(issued),
                      "retest_only": retest_only})
        return {"model_version_id": version["id"], "version_no": version["version_no"],
                "model_sha256": version["state"].get("dataset_sha256"),
                "retest_only": retest_only, "count": len(issued), "items": issued}


def detail(item_id):
    with pool.connection() as conn:
        item = judgements.retrieve(conn, item_id)
    if item is None:
        raise Problem(404, "judgement_missing", "Judgement document was not found.")
    return item


def reissue(item_id, actor_id=None):
    """Re-judge one observation under the active model, linking the new document to the old.

    This is the only way a voided document becomes signable again. If the active model is
    the same version the old document used (after a rollback), the observation is re-judged
    under it and a fresh document is issued; if a live document already exists it is
    returned unchanged.
    """
    with pool.connection() as conn:
        boundary_lock(conn)
        version = models.active(conn, lock=True)
        if version is None:
            raise Problem(409, "no_qualified_model", "No qualified model is in force; issuing is suspended.")
        previous = judgements.retrieve(conn, item_id, lock=True)
        if previous is None:
            raise Problem(404, "judgement_missing", "Judgement document was not found.")
        if previous["status"] == JudgementStatus.SIGNED:
            raise Problem(409, "judgement_signed",
                          "Signed documents are final; they keep the model and verdict they were signed under.")
        live = judgements.live_for(conn, previous["dataset_id"], previous["observation_id"], version["id"])
        if live is not None:
            return live
        observation = previous["observation"]
        verdict = algorithm.judge(version["state"], [observation])[0]
        issued = judgements.issue(conn, previous["dataset_id"], version["id"],
                                  [observation], [verdict], replaces_id=item_id)[0]
        audit.record(conn, actor_id, "judgement.reissued", item_id,
                     {"model_version_id": str(version["id"]), "replaces": str(item_id)})
        return issued


def download(item_id, actor_id=None):
    with pool.connection() as conn:
        boundary_lock(conn)
        item = judgements.retrieve(conn, item_id, lock=True)
        if item is None:
            raise Problem(404, "judgement_missing", "Judgement document was not found.")
        if item["status"] == JudgementStatus.VOIDED:
            raise Problem(409, "judgement_void",
                          "The model changed after issue; re-judge the observation before download.")
        item = judgements.mark_downloaded(conn, item_id)
        audit.record(conn, actor_id, "judgement.downloaded", item_id, {})
        return item


def sign(item_id, actor_id):
    """Sign a downloaded document, re-reading the model and verdict recorded at issue.

    The version boundary is held for the whole transaction, so a signature is either
    wholly before the switchover or judged by the version in force after it.
    """
    with pool.connection() as conn:
        boundary_lock(conn)
        item = judgements.retrieve(conn, item_id, lock=True)
        if item is None:
            raise Problem(404, "judgement_missing", "Judgement document was not found.")
        if item["status"] == JudgementStatus.SIGNED:
            return item
        if item["status"] == JudgementStatus.VOIDED:
            raise Problem(409, "judgement_void",
                          "The model changed after issue; re-judge the observation before signing.")
        version = models.retrieve(conn, item["model_version_id"])
        if version["status"] != ModelStatus.ACTIVE or not version["eligible"]:
            raise Problem(409, "judgement_stale",
                          "The model is no longer in force; re-judge the observation before signing.")
        if item["downloaded_at"] is None:
            raise Problem(409, "not_downloaded", "Download the document before signing it.")
        signed = judgements.sign(conn, item_id, actor_id)
        audit.record(conn, actor_id, "judgement.signed", item_id,
                     {"model_version_id": str(item["model_version_id"]),
                      "verdict": item["judgement"]})
        return signed


def list_items(dataset_id, status, limit, offset):
    with pool.connection() as conn:
        return judgements.latest(conn, dataset_id, status, limit, offset)
