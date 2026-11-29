"""Input contract for 舞台旋转台空载模式."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-motor-modes'
TITLE = '舞台旋转台空载模式'
METHOD = 'DBSCAN 密度聚类'
TEAM = '观浦剧院机械检测组'
WORKFLOW = '从空载扫频提取振幅、边带占比和相位差，用邻域密度区分稳定工况与离群轨迹。'
DOWNSTREAM = '输出代表扫频点、模式成员和人工复测的边界工作点。'
RESOURCE = 'motor-sweeps'
SAMPLE_FILE = 'stage-turntable-T3.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    rms_mm_s: float = Field(ge=0, le=24)
    sideband_ratio: float = Field(ge=0, le=1)
    phase_deg: float = Field(ge=-180, le=180)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    epsilon: float = Field(0.55, ge=0.15, le=2.0)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
