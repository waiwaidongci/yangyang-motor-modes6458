from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = ("id, dataset_id, observation_id, model_version_id, judgement, status, replaces_id, "
           "created_at, issued_at, downloaded_at, voided_at, voided_reason, signed_at, signed_by")


def live_for(conn, dataset_id, observation_id, version_id):
    return conn.execute(
        """SELECT * FROM judgement_items
        WHERE dataset_id=%s AND observation_id=%s AND model_version_id=%s
        AND status IN ('issued','signed')""",
        (dataset_id, observation_id, version_id),
    ).fetchone()


def issue(conn, dataset_id, version_id, observations, verdicts, replaces_id=None):
    statement = f"""INSERT INTO judgement_items
        (id,dataset_id,observation_id,model_version_id,observation,judgement,replaces_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {SUMMARY}"""
    issued = []
    for observation, verdict in zip(observations, verdicts):
        # A live document already exists for this observation under the same version (for
        # example after a rollback). Keep the existing document rather than duplicating it.
        existing = live_for(conn, dataset_id, observation["id"], version_id)
        if existing is not None:
            issued.append(existing)
            continue
        issued.append(conn.execute(statement, (
            uuid4(), dataset_id, observation["id"], version_id, Jsonb(observation),
            Jsonb(verdict), replaces_id,
        )).fetchone())
    return issued


def retrieve(conn, item_id, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT * FROM judgement_items WHERE id=%s{clause}", (item_id,)).fetchone()


def latest(conn, dataset_id, status, limit, offset):
    filters = ["TRUE"]
    args = []
    if dataset_id is not None:
        filters.append("dataset_id=%s")
        args.append(dataset_id)
    if status is not None:
        filters.append("status=%s")
        args.append(status.value if hasattr(status, "value") else status)
    return conn.execute(
        f"SELECT {SUMMARY} FROM judgement_items WHERE {' AND '.join(filters)} "
        "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (*args, limit, offset),
    ).fetchall()


def mark_downloaded(conn, item_id):
    return conn.execute(
        f"UPDATE judgement_items SET downloaded_at=now() WHERE id=%s AND status='issued' RETURNING {SUMMARY}",
        (item_id,),
    ).fetchone()


def sign(conn, item_id, actor_id):
    return conn.execute(
        f"""UPDATE judgement_items SET status='signed', signed_at=now(), signed_by=%s
        WHERE id=%s AND status='issued' RETURNING {SUMMARY}""",
        (actor_id, item_id),
    ).fetchone()


def void_unsigned_stale(conn, active_version_id, reason="model_version_changed"):
    """Void every unsigned item that no longer belongs to the version in force.

    ``active_version_id`` of ``None`` means nothing is in force (issuing is suspended), so
    every still-unsiged document is voided. Signed documents are never touched.
    """
    if active_version_id is None:
        return conn.execute(
            """UPDATE judgement_items SET status='voided', voided_at=now(), voided_reason=%s
            WHERE status='issued' RETURNING id""", (reason,),
        ).fetchall()
    return conn.execute(
        """UPDATE judgement_items SET status='voided', voided_at=now(), voided_reason=%s
        WHERE status='issued' AND model_version_id<>%s RETURNING id""",
        (reason, active_version_id),
    ).fetchall()
