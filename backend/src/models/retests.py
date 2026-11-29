SUMMARY = "dataset_id, observation_id, stable, updated_by, updated_at"


def upsert(conn, dataset_id, observation_id, stable, actor_id):
    return conn.execute(
        f"""INSERT INTO retest_cases(dataset_id,observation_id,stable,updated_by)
        VALUES (%s,%s,%s,%s) ON CONFLICT(dataset_id,observation_id)
        DO UPDATE SET stable=EXCLUDED.stable, updated_by=EXCLUDED.updated_by, updated_at=now()
        RETURNING {SUMMARY}""",
        (dataset_id, observation_id, stable, actor_id),
    ).fetchone()


def retrieve(conn, dataset_id, observation_id):
    return conn.execute(
        f"SELECT {SUMMARY} FROM retest_cases WHERE dataset_id=%s AND observation_id=%s",
        (dataset_id, observation_id),
    ).fetchone()


def for_dataset(conn, dataset_id):
    return conn.execute(
        f"SELECT {SUMMARY} FROM retest_cases WHERE dataset_id=%s ORDER BY observation_id",
        (dataset_id,),
    ).fetchall()


def expected(conn, dataset_id):
    return {
        row["observation_id"]: row["stable"]
        for row in conn.execute(
            "SELECT observation_id, stable FROM retest_cases WHERE dataset_id=%s", (dataset_id,),
        )
    }
