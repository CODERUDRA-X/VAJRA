from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool

from app.schemas.decision import PolicyAction, PolicyDecision
from app.schemas.evidence import CriticReview, EvidencePacket
from app.schemas.risk import DetectorOutput
from app.schemas.transaction import Transaction


class EvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction: Transaction
    shadow_mode: StrictBool = True


class Calibration(BaseModel):
    method: Literal["platt", "none"]
    validation_rows: int
    raw_probability: float
    calibrated_probability: float


class StageLatencies(BaseModel):
    baseline: float
    detector: float
    investigator: float
    critic: float
    policy: float
    pipeline: float


class PipelineResponse(BaseModel):
    transaction: Transaction
    detector: DetectorOutput
    evidence: EvidencePacket
    critic: CriticReview
    decision: PolicyDecision
    execution_mode: Literal["shadow", "enforce"]
    enforcement_action: PolicyAction | None
    as_of: AwareDatetime | None
    point_in_time_status: Literal["undated", "partial", "verified"]
    calibration: Calibration
    latency_ms: StageLatencies
    evaluated_gmv_inr: float = Field(gt=0)


class PortfolioMetrics(BaseModel):
    test_rows: int
    backend: str
    average_precision: float | None
    roc_auc: float | None
    hard_block_recall: float
    currency: Literal["INR"]
    legitimate_blocked_gmv: float
    r4_challenged_gmv: float
    expected_loss_saved: float
    raw_brier: float
    calibrated_brier: float
