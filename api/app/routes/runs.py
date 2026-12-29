"""Upload and query investigation runs. Use sync handlers for blocking CSV and DuckDB work."""

import logging
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Path, Request, UploadFile
from fastapi.responses import JSONResponse

from api.shared.constants import (
    ERR_MALFORMED_CSV,
    ERR_PAYLOAD_TOO_LARGE,
    ERR_RUN_ALREADY_EXISTS,
    ERR_RUN_NOT_FOUND,
    ERR_STORAGE_ERROR,
    ERR_VALIDATION_FAILED,
    MAX_REQUEST_BODY_BYTES,
    MAX_RUN_ID_LENGTH,
    MAX_UPLOAD_BYTES,
    RESERVED_RUN_IDS,
    RUN_ID_PATTERN,
    UPLOAD_CHUNK_BYTES,
)
from api.shared.errors import (
    IngestionError,
    InvalidCSVError,
    PayloadTooLargeError,
    RunAlreadyExistsError,
    RunNotFoundError,
    StorageError,
)
from api.shared.models import IngestionCounts, RowError
from api.shared.protocols import CsvIngestorProtocol, RunStoreProtocol

from .dependencies import get_csv_ingestor, get_run_store, sanitize_upload_filename
from .schemas import ErrorResponse, RunResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["runs"])


def _error_response(status_code: int, payload: ErrorResponse) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def _parse_content_length(header_value: str | None) -> int | None:
    if header_value is None:
        return None
    try:
        value = int(header_value.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _generate_run_id() -> str:
    while True:
        candidate = f"run-{uuid4().hex[:12]}"
        if candidate not in RESERVED_RUN_IDS:
            return candidate


def _reconcile_ready_counts(counts: IngestionCounts, persisted_count: int) -> IngestionCounts:
    return IngestionCounts(
        received_rows=counts.received_rows,
        valid_rows=counts.valid_rows,
        duplicate_rows=counts.duplicate_rows,
        rejected_rows=counts.rejected_rows,
        persisted_rows=persisted_count,
        accepted_rows=persisted_count,
    )


def _reconcile_failed_counts(counts: IngestionCounts) -> IngestionCounts:
    if counts.persisted_rows == 0 and counts.accepted_rows == 0:
        return counts
    return IngestionCounts(
        received_rows=counts.received_rows,
        valid_rows=counts.valid_rows,
        duplicate_rows=counts.duplicate_rows,
        rejected_rows=counts.rejected_rows,
        persisted_rows=0,
        accepted_rows=0,
    )


@router.post(
    "/runs",
    status_code=202,
    response_model=RunResponse,
    summary="Upload a custom transaction CSV and create an isolated investigation run",
    responses={
        202: {
            "model": RunResponse,
            "description": "CSV validated and atomically persisted as a ready run.",
        },
        409: {
            "model": ErrorResponse,
            "description": "Generated run identifier already exists in storage.",
        },
        413: {
            "model": ErrorResponse,
            "description": "Request body or uploaded CSV exceeds the configured size limit.",
        },
        422: {
            "model": ErrorResponse,
            "description": "CSV upload failed encoding, schema, or row validation (no partial batch persisted).",
        },
        500: {
            "model": ErrorResponse,
            "description": "Unable to persist the investigation run due to a storage error.",
        },
    },
)
def create_run(
    request: Request,
    file: Annotated[UploadFile, File(description="UTF-8 transaction CSV file (max 10 MiB).")],
    store: Annotated[RunStoreProtocol, Depends(get_run_store)],
    ingestor: Annotated[CsvIngestorProtocol, Depends(get_csv_ingestor)],
) -> RunResponse | JSONResponse:
    """Validate and atomically persist an uploaded transaction CSV as a new run.

    Note:
        FastAPI/Starlette buffers multipart bodies before this handler executes;
        the main application also enforces the raw request size with an ASGI
        middleware before multipart parsing.
    """
    buf = bytearray()
    try:
        content_length = _parse_content_length(request.headers.get("content-length"))
        if content_length is not None and content_length > MAX_REQUEST_BODY_BYTES:
            return _error_response(
                413,
                ErrorResponse(
                    code=ERR_PAYLOAD_TOO_LARGE,
                    message=f"Request body exceeds maximum allowed size of {MAX_REQUEST_BODY_BYTES} bytes.",
                ),
            )

        while True:
            chunk = file.file.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            if len(buf) + len(chunk) > MAX_UPLOAD_BYTES:
                return _error_response(
                    413,
                    ErrorResponse(
                        code=ERR_PAYLOAD_TOO_LARGE,
                        message=f"Uploaded file exceeds maximum allowed size of {MAX_UPLOAD_BYTES} bytes.",
                    ),
                )
            buf.extend(chunk)
    finally:
        file.file.close()

    safe_name = sanitize_upload_filename(file.filename)
    run_id = _generate_run_id()

    try:
        result = ingestor(bytes(buf), filename=safe_name, max_bytes=MAX_UPLOAD_BYTES)
    except PayloadTooLargeError as exc:
        return _error_response(
            413,
            ErrorResponse(
                code=exc.code or ERR_PAYLOAD_TOO_LARGE,
                message=exc.message or f"Uploaded file exceeds maximum allowed size of {MAX_UPLOAD_BYTES} bytes.",
            ),
        )
    except (InvalidCSVError, IngestionError) as exc:
        err_code = exc.code or ERR_MALFORMED_CSV
        err_message = exc.message or "Uploaded CSV could not be parsed."
        logger.warning("CSV ingestion rejected run_id=%s code=%s", run_id, err_code)
        return _error_response(
            422,
            ErrorResponse(
                code=err_code,
                message=err_message,
                errors=[
                    RowError(
                        row=exc.row,
                        field=exc.field,
                        code=err_code,
                        message=err_message,
                    )
                ],
                total_error_count=1,
                errors_truncated=False,
            ),
        )
    except Exception as exc:
        logger.error("Unexpected ingestion failure run_id=%s error_type=%s", run_id, type(exc).__name__)
        return _error_response(
            500,
            ErrorResponse(
                code=ERR_STORAGE_ERROR,
                message="Unable to process investigation run.",
            ),
        )

    try:
        if result.ok:
            committed_counts = _reconcile_ready_counts(result.counts, len(result.transfers))
            record = store.create_run_with_transfers(
                run_id=run_id,
                source=result.source,
                source_name=result.source_name,
                schema_version=result.schema_version,
                status="ready",
                file_sha256=result.file_sha256,
                transfers=result.transfers,
                counts=committed_counts,
                window_start=result.window_start,
                window_end=result.window_end,
                assumptions=result.assumptions,
                warnings=result.warnings,
                errors=[],
                total_error_count=0,
                errors_truncated=False,
            )
            return RunResponse.model_validate(record.model_dump())

        failed_counts = _reconcile_failed_counts(result.counts)
        record = store.create_run_with_transfers(
            run_id=run_id,
            source=result.source,
            source_name=result.source_name,
            schema_version=result.schema_version,
            status="failed",
            file_sha256=result.file_sha256,
            transfers=[],
            counts=failed_counts,
            window_start=result.window_start,
            window_end=result.window_end,
            assumptions=result.assumptions,
            warnings=result.warnings,
            errors=result.errors,
            total_error_count=result.total_error_count,
            errors_truncated=result.errors_truncated,
        )
    except RunAlreadyExistsError:
        logger.warning("Run ID conflict persisting run_id=%s", run_id)
        return _error_response(
            409,
            ErrorResponse(
                code=ERR_RUN_ALREADY_EXISTS,
                message=f"Run '{run_id}' already exists.",
            ),
        )
    except StorageError as exc:
        logger.error("Storage failure persisting run_id=%s error_type=%s", run_id, type(exc).__name__)
        return _error_response(
            500,
            ErrorResponse(
                code=ERR_STORAGE_ERROR,
                message="Unable to persist investigation run.",
            ),
        )
    except Exception as exc:
        logger.error("Unexpected persistence failure run_id=%s error_type=%s", run_id, type(exc).__name__)
        return _error_response(
            500,
            ErrorResponse(
                code=ERR_STORAGE_ERROR,
                message="Unable to persist investigation run.",
            ),
        )

    return _error_response(
        422,
        ErrorResponse(
            code=ERR_VALIDATION_FAILED,
            message="CSV upload failed validation and no transfers were persisted.",
            run_id=record.run_id,
            status=record.status,
            counts=record.counts,
            warnings=record.warnings,
            errors=record.errors,
            total_error_count=record.total_error_count,
            errors_truncated=record.errors_truncated,
        ),
    )


@router.get(
    "/runs/{run_id}",
    status_code=200,
    response_model=RunResponse,
    summary="Retrieve metadata and row accounting for an investigation run",
    responses={
        200: {
            "model": RunResponse,
            "description": "Investigation run metadata and exact accounting summary.",
        },
        404: {
            "model": ErrorResponse,
            "description": "Run does not exist or refers to a reserved sample fixture.",
        },
        422: {
            "model": ErrorResponse,
            "description": "run_id failed format validation.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Unable to retrieve the investigation run due to a storage error.",
        },
    },
)
def get_run(
    run_id: Annotated[
        str,
        Path(
            min_length=1,
            max_length=MAX_RUN_ID_LENGTH,
            pattern=RUN_ID_PATTERN,
            description="Unique investigation run identifier.",
        ),
    ],
    store: Annotated[RunStoreProtocol, Depends(get_run_store)],
) -> RunResponse | JSONResponse:
    """Return metadata and exact row accounting for a persisted investigation run."""
    if run_id.casefold() in RESERVED_RUN_IDS:
        return _error_response(
            404,
            ErrorResponse(
                code=ERR_RUN_NOT_FOUND,
                message=(
                    f"Run '{run_id}' is a reserved sample fixture. "
                    "Query /api/v1/runs/demo/cases/case-01 instead."
                ),
            ),
        )

    try:
        record = store.get_run(run_id)
    except RunNotFoundError:
        return _error_response(
            404,
            ErrorResponse(
                code=ERR_RUN_NOT_FOUND,
                message=f"Run '{run_id}' was not found.",
            ),
        )
    except StorageError as exc:
        logger.error("Storage failure reading run_id=%s error_type=%s", run_id, type(exc).__name__)
        return _error_response(
            500,
            ErrorResponse(
                code=ERR_STORAGE_ERROR,
                message="Unable to retrieve investigation run.",
            ),
        )
    except Exception as exc:
        logger.error("Unexpected failure reading run_id=%s error_type=%s", run_id, type(exc).__name__)
        return _error_response(
            500,
            ErrorResponse(
                code=ERR_STORAGE_ERROR,
                message="Unable to retrieve investigation run.",
            ),
        )

    return RunResponse.model_validate(record.model_dump())
