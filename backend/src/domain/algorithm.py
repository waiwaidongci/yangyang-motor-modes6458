"""Identify full-turn phase-aware idle modes and judge sweeps by their core neighbourhood."""
import numpy as np
from sklearn.cluster import DBSCAN
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


AMPLITUDE_FIELDS = ["rms_mm_s", "sideband_ratio"]
MINIMUM_CORE_POINTS = 5
SPACE = "standardized amplitude plus full-turn phase (sine and cosine)"


def _embed(rows, scaler=None):
    amplitude = matrix(rows, AMPLITUDE_FIELDS)
    angle = np.radians(matrix(rows, ["phase_deg"]).ravel())
    scaler = scaler if scaler is not None else StandardScaler().fit(amplitude)
    return np.column_stack((scaler.transform(amplitude), np.sin(angle), np.cos(angle))), scaler


def _embed_with_state(state, rows):
    mean = np.asarray(state["scaler"]["mean"], dtype=float)
    scale = np.asarray(state["scaler"]["scale"], dtype=float)
    amplitude = matrix(rows, state["scaler"]["fields"])
    phase = np.radians(matrix(rows, ["phase_deg"]).ravel())
    return np.column_stack(((amplitude - mean) / scale, np.sin(phase), np.cos(phase)))


def _model_state(scaler, epsilon, rows, core_indices, labels, data, holdout):
    return {
        "space": SPACE,
        "scaler": {
            "fields": list(AMPLITUDE_FIELDS),
            "mean": [float(value) for value in scaler.mean_],
            "scale": [float(value) for value in scaler.scale_],
        },
        "epsilon": float(epsilon),
        "minimum_core_points": MINIMUM_CORE_POINTS,
        "core_points": [
            {"id": rows[index]["id"], "cluster_id": int(labels[index]),
             "point": [float(value) for value in data[index]]}
            for index in core_indices
        ],
        "holdout_ids": sorted(holdout),
        "training_ids": [row["id"] for row in rows],
    }


def judge(state, rows):
    """Judge observations against the core neighbourhood of an approved model.

    A sweep is stable when it lies within ``epsilon`` of at least one core sample in the
    model's embedding. That is the same density-reachability relation DBSCAN used when the
    model was fitted, so a bounded distance to a core sample is the whole decision rule.
    """
    cores = state.get("core_points") or []
    rows = list(rows)
    if not cores or not rows:
        return [
            {"id": row["id"], "stable": False, "distance": None, "margin": None,
             "nearest_core_id": None, "cluster_id": None, "membership": "outlier"}
            for row in rows
        ]
    epsilon = float(state["epsilon"])
    points = np.asarray([core["point"] for core in cores], dtype=float)
    vectors = _embed_with_state(state, rows)
    # Chunk the pairwise distances so a large batch against a large core set stays bounded.
    nearest = np.empty(len(vectors), dtype=np.int64)
    nearest_distance = np.empty(len(vectors), dtype=float)
    for start in range(0, len(vectors), 256):
        block = vectors[start:start + 256]
        distances = np.linalg.norm(block[:, None, :] - points[None, :, :], axis=2)
        local = np.argmin(distances, axis=1)
        nearest[start:start + len(block)] = local
        nearest_distance[start:start + len(block)] = distances[np.arange(len(block)), local]
    result = []
    for row, distance, position in zip(rows, nearest_distance, nearest):
        closest = cores[int(position)]
        stable = bool(distance <= epsilon)
        result.append({
            "id": row["id"],
            "stable": stable,
            "distance": number(distance),
            "margin": number(epsilon - float(distance)),
            "nearest_core_id": closest["id"],
            "cluster_id": closest["cluster_id"] if stable else None,
            "membership": "core_neighbourhood" if stable else "outlier",
        })
    return result


def evaluate(rows, params, holdout_ids=None):
    """Fit on the non-held-out rows, then judge held-out retest points by core neighbourhood."""
    holdout = {str(identifier) for identifier in (holdout_ids or [])}
    fit_rows = [row for row in rows if row["id"] not in holdout]
    data, scaler = _embed(fit_rows)
    model = DBSCAN(eps=params.epsilon, min_samples=MINIMUM_CORE_POINTS).fit(data)
    labels = model.labels_
    core_indices = sorted(int(index) for index in model.core_sample_indices_)
    state = _model_state(scaler, params.epsilon, fit_rows, core_indices, labels, data, holdout)
    verdicts = {item["id"]: item for item in judge(state, [row for row in rows if row["id"] in holdout])}

    modes = []
    for group in sorted(set(labels) - {-1}):
        members = np.flatnonzero(labels == group)
        cluster = data[members]
        medoid = members[np.argmin(np.linalg.norm(cluster - cluster.mean(axis=0), axis=1))]
        modes.append({"cluster_id": int(group), "members": len(members), "representative": fit_rows[medoid]["id"]})

    fitted_positions = {row["id"]: position for position, row in enumerate(fit_rows)}
    records = []
    for row in rows:
        if row["id"] in holdout:
            verdict = verdicts[row["id"]]
            records.append({
                "id": row["id"],
                "cluster_id": verdict["cluster_id"] if verdict["cluster_id"] is not None else -1,
                "membership": "boundary" if verdict["stable"] else "noise",
                "review": True,
            })
            continue
        position = fitted_positions[row["id"]]
        label = int(labels[position])
        records.append({
            "id": row["id"], "cluster_id": label,
            "membership": "noise" if label < 0 else ("core" if position in core_indices else "boundary"),
            "review": position not in core_indices,
        })

    diagnostics = {"mode_catalog": modes, "minimum_core_points": MINIMUM_CORE_POINTS, "phase_embedding": "sine and cosine"}
    if holdout:
        diagnostics["hold_out"] = {"count": len(holdout), "ids": sorted(holdout)}
    return {
        "metrics": {"noise_fraction": number(np.mean([record["membership"] == "noise" for record in records])),
                    "cluster_count": len(modes)},
        "diagnostics": diagnostics,
        "records": records,
        "model": state,
    }
