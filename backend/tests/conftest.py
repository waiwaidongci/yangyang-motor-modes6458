import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("DATABASE_URL", os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:55432/lab_test"))
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:56379/0")
os.environ.setdefault("JWT_SECRET", "test-secret-" + "a" * 40)
os.environ.setdefault("SEED_DEMO", "false")

import fakeredis  # noqa: E402
import pytest  # noqa: E402

from src import cache  # noqa: E402
from src.database import migrate, pool  # noqa: E402


class QuotaRedis(fakeredis.FakeRedis):
    """FakeRedis without Lua: the quota script is an INCR counter with a window expiry."""

    def eval(self, script, numkeys, *args):
        key, window = args[0], args[1]
        count = self.incr(key)
        if count == 1:
            self.expire(key, int(window))
        return count


cache.client = QuotaRedis()

pool.open(wait=True)
migrate()

TABLES = ("judgement_items, model_versions, retest_cases, reviews, audit_events, "
          "runs, datasets, users")


@pytest.fixture()
def conn():
    with pool.connection() as connection:
        yield connection


@pytest.fixture(autouse=True)
def clean():
    # Clear in its own short transaction so later connections are not blocked by the
    # ACCESS EXCLUSIVE locks TRUNCATE takes.
    with pool.connection() as connection:
        connection.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    yield
    with pool.connection() as connection:
        connection.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")


@pytest.fixture()
def users():
    from src.security import password_digest

    created = {}
    with pool.connection() as connection:
        for role in ("analyst", "reviewer", "reader"):
            created[role] = connection.execute(
                "INSERT INTO users(id,username,role,password_hash) "
                "VALUES (gen_random_uuid(),%s,%s,%s) RETURNING id",
                (role, role, password_digest("Local-motor-2026!")),
            ).fetchone()["id"]
    return created
