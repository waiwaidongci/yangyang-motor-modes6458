from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = ("id, version_no, source_run_id, dataset_id, parameters, metrics, gate, comparison, "
           "incumbent_id, status, eligible, activated_at, created_at")


def create(conn, run, state, gate, comparison, incumbent_id):
    return conn.execute(
        f"""INSERT INTO model_versions(id,source_run_id,dataset_id,parameters,state,metrics,gate,
        comparison,incumbent_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {SUMMARY}""",
        (uuid4(), run["id"], run["dataset_id"], Jsonb(run["parameters"]),
         Jsonb({**state, "dataset_sha256": run["report"]["dataset_sha256"]}),
         Jsonb(run["report"]["metrics"]), Jsonb(gate), Jsonb(comparison),
         incumbent_id),
    ).fetchone()


def retrieve(conn, version_id, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT * FROM model_versions WHERE id=%s{clause}", (version_id,)).fetchone()


def active(conn, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT * FROM model_versions WHERE status='active'{clause}").fetchone()


def by_source_run(conn, run_id):
    return conn.execute(f"SELECT {SUMMARY} FROM model_versions WHERE source_run_id=%s", (run_id,)).fetchone()


def latest(conn, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM model_versions ORDER BY version_no DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def newest_eligible(conn, exclude_id):
    """Newest version that still meets its recorded comparison, besides ``exclude_id``."""
    if exclude_id is None:
        return conn.execute(
            f"""SELECT {SUMMARY} FROM model_versions
            WHERE eligible AND activated_at IS NOT NULL
            ORDER BY version_no DESC LIMIT 1""",
        ).fetchone()
    return conn.execute(
        f"""SELECT {SUMMARY} FROM model_versions
        WHERE id<>%s AND eligible AND activated_at IS NOT NULL
        ORDER BY version_no DESC LIMIT 1""", (exclude_id,),
    ).fetchone()


def most_recent_activated(conn):
    """Standing model of record, active or not, used when no version is active."""
    return conn.execute(
        "SELECT * FROM model_versions WHERE activated_at IS NOT NULL "
        "ORDER BY version_no DESC LIMIT 1",
    ).fetchone()


def all_activated(conn):
    return conn.execute(
        "SELECT * FROM model_versions WHERE activated_at IS NOT NULL ORDER BY version_no"
    ).fetchall()


def activate(conn, version_id):
    return conn.execute(
        "UPDATE model_versions SET status='active', eligible=true, "
        "activated_at=coalesce(activated_at, now()) WHERE id=%s RETURNING id", (version_id,),
    ).fetchone()


def retire(conn, version_id):
    conn.execute(
        "UPDATE model_versions SET status='retired' WHERE id=%s AND status='active'", (version_id,),
    )


def set_eligible(conn, version_id, eligible, comparison=None):
    if comparison is None:
        conn.execute("UPDATE model_versions SET eligible=%s WHERE id=%s", (eligible, version_id))
    else:
        conn.execute("UPDATE model_versions SET eligible=%s, comparison=%s WHERE id=%s",
                     (eligible, Jsonb(comparison), version_id))
