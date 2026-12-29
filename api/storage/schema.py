"""DuckDB DDL definitions for FreezeFrame investigation runs and transfers.

This schema intentionally leaves the synthetic `demo_transfers` table untouched.
"""

from typing import Final

import duckdb

RUNS_TABLE_DDL: Final[str] = """
CREATE TABLE IF NOT EXISTS runs (
    run_id VARCHAR PRIMARY KEY,
    source VARCHAR NOT NULL,
    source_name VARCHAR NOT NULL,
    schema_version VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    file_sha256 VARCHAR,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    window_start TIMESTAMPTZ,
    window_end TIMESTAMPTZ,
    received_rows INTEGER NOT NULL,
    valid_rows INTEGER NOT NULL,
    duplicate_rows INTEGER NOT NULL,
    rejected_rows INTEGER NOT NULL,
    persisted_rows INTEGER NOT NULL,
    accepted_rows INTEGER NOT NULL,
    assumptions_json VARCHAR NOT NULL,
    warnings_json VARCHAR NOT NULL,
    errors_json VARCHAR NOT NULL,
    total_error_count INTEGER NOT NULL,
    errors_truncated BOOLEAN NOT NULL,
    CHECK (status IN ('processing', 'ready', 'failed')),
    CHECK (received_rows >= 0),
    CHECK (valid_rows >= 0),
    CHECK (duplicate_rows >= 0),
    CHECK (rejected_rows >= 0),
    CHECK (persisted_rows >= 0),
    CHECK (accepted_rows >= 0),
    CHECK (total_error_count >= 0),
    CHECK (received_rows = valid_rows + duplicate_rows + rejected_rows),
    CHECK (accepted_rows = persisted_rows),
    CHECK (persisted_rows <= valid_rows),
    CHECK (
        (status = 'ready' AND persisted_rows = valid_rows)
        OR (status IN ('processing', 'failed') AND persisted_rows = 0)
    )
);
""".strip()

TRANSFERS_TABLE_DDL: Final[str] = """
CREATE TABLE IF NOT EXISTS transfers (
    run_id VARCHAR NOT NULL,
    transfer_id VARCHAR NOT NULL,
    sender_id VARCHAR NOT NULL,
    receiver_id VARCHAR NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    available_at TIMESTAMPTZ NOT NULL,
    observed_at_assumed BOOLEAN NOT NULL DEFAULT FALSE,
    paid_minor BIGINT NOT NULL,
    paid_currency VARCHAR NOT NULL,
    paid_currency_scale INTEGER,
    received_minor BIGINT NOT NULL,
    received_currency VARCHAR NOT NULL,
    received_currency_scale INTEGER,
    paid_raw VARCHAR,
    received_raw VARCHAR,
    source_row_id VARCHAR NOT NULL,
    PRIMARY KEY (run_id, transfer_id),
    CHECK (available_at = GREATEST(occurred_at, observed_at)),
    CHECK (paid_minor > 0),
    CHECK (received_minor > 0),
    CHECK (paid_currency_scale IS NULL OR paid_currency_scale >= 0),
    CHECK (received_currency_scale IS NULL OR received_currency_scale >= 0)
);
""".strip()


def initialize_schema(db: duckdb.DuckDBPyConnection) -> None:
    """Create ingestion tables idempotently without modifying `demo_transfers`."""
    db.execute(RUNS_TABLE_DDL)
    db.execute(TRANSFERS_TABLE_DDL)
    db.execute("""CREATE TABLE IF NOT EXISTS investigation_reviews (
        review_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL,
        case_id VARCHAR NOT NULL, review_json VARCHAR NOT NULL, snapshot_json VARCHAR NOT NULL
    )""")
