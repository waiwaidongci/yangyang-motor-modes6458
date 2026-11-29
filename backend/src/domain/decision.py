"""Handoff criterion for 舞台旋转台空载模式."""


RULE = {"metric": 'noise_fraction', "operator": '<=', "threshold": 0.22,
        "success_action": 'register_idle_motor_modes', "fallback_action": 'review_mode_boundaries'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
