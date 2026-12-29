"""Isolated, resettable, complaint-based simulation."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from api.app.ingestion import parse_custom_csv
from api.replay.engine import Example, IncompleteLedger, check_example, simulate
from api.shared.errors import IngestionError

from .schemas import DetailErrorResponse, ValidationErrorResponse

router = APIRouter(prefix="/api/v1", tags=["simulation"])
FIXTURES = Path(__file__).resolve().parents[3] / "contracts"


class ReplayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    example_id: Literal["dispute-v1"] = "dispute-v1"
    onward_amount_paise: int = Field(600000, strict=True, ge=600000, le=900000)
    hold_times: tuple[AwareDatetime, AwareDatetime] = (
        datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
        datetime(2026, 1, 1, 9, 9, tzinfo=UTC),
    )


class ReplaySkippedEvent(BaseModel):
    transfer_id: str
    reason: str


class ReplayHistoryStep(BaseModel):
    transfer_id: str
    occurred_at: AwareDatetime
    amount_paise: int
    skipped_reason: str | None = None
    balances_paise: dict[str, int]


class ReplayScenario(BaseModel):
    hold_at: AwareDatetime
    balances_paise: dict[str, int]
    total_paise: int
    disputed_paise: int
    legitimate_paise: int
    bounds_paise: list[int]
    skipped: list[ReplaySkippedEvent]
    history: list[ReplayHistoryStep]


class ReplayResponse(BaseModel):
    available: Literal[True]
    example_id: str
    currency: str
    onward_amount_paise: int
    account: str
    complaint_at: AwareDatetime
    end_at: AwareDatetime
    disputed_ids: list[str]
    opening_paise: dict[str, int]
    scenarios: list[ReplayScenario]
    disputed_difference_paise: int
    legitimate_difference_paise: int
    assumptions: list[str]


class ReplayUnavailableResponse(BaseModel):
    available: Literal[False]
    reason: str
    scenarios: list[ReplayScenario]


@router.post(
    "/replay",
    responses={
        200: {"model": ReplayResponse | ReplayUnavailableResponse},
        422: {"model": DetailErrorResponse | ValidationErrorResponse},
    },
)
def replay(body: ReplayInput):
    """Compare two B-only outgoing holds. An empty JSON object resets the example."""
    try:
        example = Example.model_validate_json((FIXTURES / "replay.json").read_bytes())
        source = parse_custom_csv(
            (FIXTURES / "transfers.csv").read_bytes(), filename="transfers.csv"
        )
        if not source.ok or source.counts.duplicate_rows:
            raise IncompleteLedger("Invalid or duplicated example payments.")
        check_example(example, source.transfers)
        early, late = (t.astimezone(UTC) for t in body.hold_times)
        if not example.complaint_at <= early < late <= example.end_at:
            raise HTTPException(
                422, "Use two increasing hold times from the complaint to ledger end."
            )
        scenarios = [
            simulate(example, source.transfers, body.onward_amount_paise, t) for t in (early, late)
        ]
    except IncompleteLedger as exc:
        return {"available": False, "reason": str(exc), "scenarios": []}
    except (OSError, ValidationError, IngestionError):
        return {
            "available": False,
            "reason": "Missing or invalid opening balances, complaint or ledger.",
            "scenarios": [],
        }
    return {
        "available": True,
        "example_id": example.example_id,
        "currency": "INR",
        "onward_amount_paise": body.onward_amount_paise,
        "account": "B",
        "complaint_at": example.complaint_at,
        "end_at": example.end_at,
        "disputed_ids": example.disputed_ids,
        "opening_paise": example.opening_paise,
        "scenarios": scenarios,
        "disputed_difference_paise": scenarios[0]["disputed_paise"]
        - scenarios[1]["disputed_paise"],
        "legitimate_difference_paise": scenarios[0]["legitimate_paise"]
        - scenarios[1]["legitimate_paise"],
        "assumptions": [
            "Fictional example. No actual hold or recovery.",
            "Proportional mixing. B accepts credits. No fees, retries or other funds.",
            "X is outside the tracked group. Bounds apply to B alone.",
        ],
    }
