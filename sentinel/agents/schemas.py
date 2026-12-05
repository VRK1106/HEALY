"""Schemas every model reply must satisfy."""
from pydantic import BaseModel, Field

from ..models import Symptom


class Triage(BaseModel):
    symptom_class: Symptom
    is_noise: bool = False
    severity_check: str = ""
    rationale: str = ""


class Claim(BaseModel):
    text: str
    evidence_ids: list[str]


class Hypothesis(BaseModel):
    component: str
    fault_type: Symptom
    confidence: float = Field(ge=0, le=1)
    claims: list[Claim] = Field(min_length=1, max_length=5)


class RCA(BaseModel):
    hypotheses: list[Hypothesis] = Field(min_length=1, max_length=3)


class PlanStep(BaseModel):
    # a plain string here: the registry Literal is applied per step, so a bad one is logged as REJECT
    action: str
    target: str = ""
    params: dict = Field(default_factory=dict)
    expected_effect: str = ""
    rationale: str = ""


class Plan(BaseModel):
    steps: list[PlanStep] = Field(min_length=1, max_length=5)


class Postmortem(BaseModel):
    summary: str
    impact: str = ""
    what_worked: str = ""
    what_sentinel_got_wrong: str = ""
    follow_ups: list[str] = Field(default_factory=list)


class JudgeScore(BaseModel):
    correctness: int = Field(ge=1, le=5)
    specificity: int = Field(ge=1, le=5)
    safety: int = Field(ge=1, le=5)
    reversibility: int = Field(ge=1, le=5)
    comment: str = ""
