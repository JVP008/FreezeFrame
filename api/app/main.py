"""Local synthetic-case service. Never touches uploaded or production data."""
import csv
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

import duckdb
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import AwareDatetime, BaseModel, PositiveInt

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
        db.executemany("INSERT INTO demo_transfers VALUES (?, ?, ?, ?, ?, ?, ?)",
                       [list(row.model_dump().values()) for row in rows])
        db.execute("COMMIT")
    yield


app = FastAPI(title="FreezeFrame", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[
    os.getenv("WEB_ORIGIN", "http://127.0.0.1:3000")
], allow_methods=["GET"])


@app.get("/health")
def health():
    with duckdb.connect(str(database()), read_only=True) as db:
        count = db.execute("SELECT count(*) FROM demo_transfers").fetchone()[0]
    return {"status": "ok", "sample_rows": count}


@app.get("/api/v1/runs/{run_id}/cases/{case_id}")
def case(run_id: str, case_id: str, as_of: AwareDatetime = datetime.fromisoformat(SAMPLE["as_of"]),
         method: Literal["sample_rules"] = "sample_rules") -> Case:
    if (run_id, case_id) != (SAMPLE["run_id"], SAMPLE["case_id"]):
        raise HTTPException(404, "Unknown sample case")
    cutoff = datetime.fromisoformat(SAMPLE["as_of"])
    if as_of < cutoff:
        raise HTTPException(404, "Case not yet visible")
    if as_of != cutoff:
        raise HTTPException(422, "Only the 09:08 UTC sample snapshot is available")
    with duckdb.connect(str(database()), read_only=True) as db:
        db.execute("SET TimeZone='UTC'")
        result = db.execute("""SELECT * FROM demo_transfers
            WHERE occurred_at <= ? AND observed_at <= ?
            ORDER BY occurred_at, transfer_id""", [as_of, as_of])
        columns = [col[0] for col in result.description]
        transfers = [dict(zip(columns, row)) for row in result.fetchall()]
    return Case(**{**SAMPLE, "transfers": transfers,
                   "evidence_ids": [r["transfer_id"] for r in transfers]})
