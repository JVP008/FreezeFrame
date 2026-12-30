"""Local investigation runs and a separate synthetic demo case."""

import csv
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

import duckdb
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, PositiveInt

from api.app.ingestion import parse_custom_csv
from api.app.routes import ErrorResponse, get_csv_ingestor, get_run_store, router
from api.app.routes.communities import router as communities_router
from api.app.routes.evaluations import router as evaluations_router
from api.app.routes.investigations import router as case_router
from api.app.routes.replay import router as replay_router
from api.app.routes.runs import create_run, get_run
from api.app.routes.samples import router as samples_router
from api.app.upload_limit import UploadLimit
from api.shared.constants import ERR_VALIDATION_FAILED
from api.shared.models import RowError
from api.storage import DuckDBStore

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
SAMPLE = json.loads((ROOT / "contracts/case.json").read_text(encoding="utf8"))


class Transfer(BaseModel):
    transfer_id: str
    sender_id: str
    receiver_id: str
    occurred_at: AwareDatetime
    amount_paise: PositiveInt
    currency: Literal["INR"]
    observed_at: AwareDatetime


class Account(BaseModel):
    id: str


class Case(BaseModel):
    run_id: str
    case_id: str
    source: str
    as_of: AwareDatetime
    first_alert_at: AwareDatetime
    method: str
    anchor_accounts: list[str]
    nodes: list[Account]
    transfers: list[Transfer]
    evidence_ids: list[str]
    later_evidence_ids: list[str]
    reasons: list[str]
    cautions: list[str]


def database():
    return ROOT / os.getenv("FREEZEFRAME_DB", "local_data/demo.duckdb")


@asynccontextmanager
async def lifespan(app: FastAPI):
    path = database()
    path.parent.mkdir(parents=True, exist_ok=True)
    with (ROOT / "contracts/transfers.csv").open(encoding="utf8", newline="") as f:
        rows = [Transfer(**row) for row in csv.DictReader(f)]
    with duckdb.connect(str(path)) as db:
        db.execute("BEGIN")
        db.execute("""CREATE OR REPLACE TABLE demo_transfers (
            transfer_id VARCHAR PRIMARY KEY, sender_id VARCHAR, receiver_id VARCHAR,
            occurred_at TIMESTAMPTZ, amount_paise BIGINT, currency VARCHAR,
            observed_at TIMESTAMPTZ)""")
        db.executemany(
            "INSERT INTO demo_transfers VALUES (?, ?, ?, ?, ?, ?, ?)",
            [list(row.model_dump().values()) for row in rows],
        )
        db.execute("COMMIT")
    store = DuckDBStore(path)
    store.initialize()
    app.state.run_store = store
    yield


class HealthResponse(BaseModel):
    status: Literal["ok"]
    sample_rows: int


app = FastAPI(title="FreezeFrame", lifespan=lifespan)
app.dependency_overrides[get_run_store] = lambda: app.state.run_store
app.dependency_overrides[get_csv_ingestor] = lambda: parse_custom_csv
app.include_router(router)
app.include_router(replay_router)
app.include_router(case_router)
app.include_router(communities_router)
app.include_router(samples_router)
app.include_router(evaluations_router)
app.add_middleware(UploadLimit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("WEB_ORIGIN", "http://127.0.0.1:3000")],
    allow_methods=["GET", "POST"],
    expose_headers=["Content-Disposition"],
)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    """Keep transport errors on the run endpoints consistent with CSV errors."""
    if request.scope.get("endpoint") not in (create_run, get_run):
        return await request_validation_exception_handler(request, exc)
    issues = [
        RowError(field=str(item["loc"][-1]), code=item["type"], message=item["msg"])
        for item in exc.errors()
    ]
    error = ErrorResponse(
        code=ERR_VALIDATION_FAILED,
        message="Invalid run request.",
        errors=issues,
        total_error_count=len(issues),
    )
    return JSONResponse(status_code=422, content=error.model_dump(mode="json"))


@app.get("/health", response_model=HealthResponse)
def health():
    with duckdb.connect(str(database())) as db:
        count = db.execute("SELECT count(*) FROM demo_transfers").fetchone()[0]
    return {"status": "ok", "sample_rows": count}


def sample_case(run_id: str, case_id: str, as_of: datetime | None, method: str) -> dict:
    as_of = as_of or datetime.fromisoformat(SAMPLE["as_of"])
    if method != "sample_rules":
        raise HTTPException(422, "Only sample_rules is available for the fixture.")
    if (run_id, case_id) != (SAMPLE["run_id"], SAMPLE["case_id"]):
        raise HTTPException(404, "Unknown sample case")
    cutoff = datetime.fromisoformat(SAMPLE["as_of"])
    if as_of < cutoff:
        raise HTTPException(404, "Case not yet visible")
    if as_of != cutoff:
        raise HTTPException(422, "Only the 09:08 UTC sample snapshot is available")
    with duckdb.connect(str(database())) as db:
        db.execute("SET TimeZone='UTC'")
        result = db.execute(
            """SELECT * FROM demo_transfers
            WHERE occurred_at <= ? AND observed_at <= ?
            ORDER BY occurred_at, transfer_id""",
            [as_of, as_of],
        )
        columns = [col[0] for col in result.description]
        transfers = [dict(zip(columns, row)) for row in result.fetchall()]
    return Case(
        **{**SAMPLE, "transfers": transfers, "evidence_ids": [r["transfer_id"] for r in transfers]}
    ).model_dump(mode="json")


app.state.sample_case = sample_case
