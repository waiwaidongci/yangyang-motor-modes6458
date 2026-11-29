"""Compare candidate and incumbent models on one fixed retest set."""
from src.domain.algorithm import judge


METRIC = "misjudged_retest_points"


def _errors(state, rows, expected):
    verdicts = {item["id"]: item for item in judge(state, rows)}
    return sum(1 for row in rows if verdicts[row["id"]]["stable"] != expected[row["id"]])


def compare(candidate_state, incumbent_state, rows, expected):
    """Score both models on the retest points held out of the candidate's own batch.

    Each model judges the same observations independently; only its own core neighbourhood
    and its own embedding scaling are used. The candidate takes over when it makes strictly
    fewer mistakes than the incumbent on those points.
    """
    if not rows:
        raise ValueError("The candidate batch has no held-out retest points to compare on.")
    candidate_errors = _errors(candidate_state, rows, expected)
    incumbent_errors = _errors(incumbent_state, rows, expected) if incumbent_state else None
    return {
        "metric": METRIC,
        "count": len(rows),
        "candidate_errors": candidate_errors,
        "incumbent_errors": incumbent_errors,
        "better": incumbent_state is not None and candidate_errors < incumbent_errors,
        "observation_ids": [row["id"] for row in rows],
    }
