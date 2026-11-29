"""Serialise sign-off against version changes on a single advisory boundary."""
from src.database import pool


BOUNDARY = 71929


def boundary_lock(conn):
    """Take the version-switch boundary for the rest of this transaction.

    Every issue, download, sign-off, and model switch acquires it, so a signature is
    either wholly before a version takes effect or wholly after it.
    """
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (BOUNDARY,))


def in_transaction(work):
    with pool.connection() as conn:
        boundary_lock(conn)
        return work(conn)
