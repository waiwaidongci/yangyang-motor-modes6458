"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    if i in (26, 63, 111, 155):
        return {"rms_mm_s": 9 + i % 4, "sideband_ratio": 0.65, "phase_deg": i % 80 - 42}
    group = i % 3
    return {"rms_mm_s": rng.normal((2.1, 5.8, 8.2)[group], 0.2),
            "sideband_ratio": rng.normal((0.12, 0.23, 0.39)[group], 0.016),
            "phase_deg": (rng.normal((-177, 64, -58)[group], 6) + 180) % 360 - 180}


def sample_rows():
    rng = np.random.default_rng(566)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"motor-m-{i + 1:03d}", **values})
    return rows
