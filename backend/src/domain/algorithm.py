"""Identify full-turn phase-aware idle modes and their representative sweeps."""
import numpy as np
from sklearn.cluster import DBSCAN
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


def evaluate(rows, params):
    amplitude = matrix(rows, ["rms_mm_s", "sideband_ratio"])
    angle = np.radians(matrix(rows, ["phase_deg"]).ravel())
    data = np.column_stack((StandardScaler().fit_transform(amplitude), np.sin(angle), np.cos(angle)))
    model = DBSCAN(eps=params.epsilon, min_samples=5).fit(data)
    labels = model.labels_
    cores = set(model.core_sample_indices_)
    modes = []
    for group in sorted(set(labels) - {-1}):
        members = np.flatnonzero(labels == group)
        cluster = data[members]
        medoid = members[np.argmin(np.linalg.norm(cluster - cluster.mean(axis=0), axis=1))]
        modes.append({"cluster_id": int(group), "members": len(members), "representative": rows[medoid]["id"]})
    return {
        "metrics": {"noise_fraction": number(np.mean(labels < 0)), "cluster_count": len(modes)},
        "diagnostics": {"mode_catalog": modes, "minimum_core_points": 5, "phase_embedding": "sine and cosine"},
        "records": [
            {"id": row["id"], "cluster_id": int(label),
             "membership": "noise" if label < 0 else ("core" if idx in cores else "boundary"),
             "review": idx not in cores}
            for idx, (row, label) in enumerate(zip(rows, labels))
        ],
    }
