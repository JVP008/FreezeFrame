"""FastAPI dependency providers and upload helpers for run ingestion routes."""

import unicodedata

from api.shared.protocols import CsvIngestorProtocol, RunStoreProtocol

DEFAULT_UPLOAD_FILENAME = "upload.csv"
MAX_FILENAME_LENGTH = 128
MAX_EXTENSION_LENGTH = 16


def get_run_store() -> RunStoreProtocol:
    """Provide the configured ``RunStoreProtocol`` implementation.

    Raises:
        RuntimeError: Always raised unless overridden via
            ``app.dependency_overrides[get_run_store]`` during app wiring or tests.
    """
    raise RuntimeError(
        "RunStoreProtocol dependency is not configured. "
        "Override get_run_store via app.dependency_overrides in api.app.main "
        "or your test application."
    )


def get_csv_ingestor() -> CsvIngestorProtocol:
    """Provide the configured ``CsvIngestorProtocol`` callable.

    Raises:
        RuntimeError: Always raised unless overridden via
            ``app.dependency_overrides[get_csv_ingestor]`` during app wiring or tests.
    """
    raise RuntimeError(
        "CsvIngestorProtocol dependency is not configured. "
        "Override get_csv_ingestor via app.dependency_overrides in api.app.main "
        "or your test application."
    )


def sanitize_upload_filename(raw: str | None) -> str:
    """Return a safe basename for an uploaded CSV filename.

    Strips POSIX (``/``) and Windows (``\\``) directory prefixes, removes
    Unicode control characters (including CR/LF/NUL), caps length while
    preserving a short extension when present, and falls back to
    ``"upload.csv"`` when empty or unsafe (for example ``"."`` or ``".."``).
    """
    if not raw:
        return DEFAULT_UPLOAD_FILENAME

    # Remove both POSIX and Windows directory components regardless of host OS.
    basename = raw.replace("\\", "/").rsplit("/", 1)[-1]

    cleaned = "".join(
        ch for ch in basename if not unicodedata.category(ch).startswith("C")
    ).strip()

    if not cleaned or cleaned in {".", ".."}:
        return DEFAULT_UPLOAD_FILENAME

    if len(cleaned) > MAX_FILENAME_LENGTH:
        dot = cleaned.rfind(".")
        ext = cleaned[dot:] if 0 < dot < len(cleaned) - 1 else ""
        if ext and len(ext) <= MAX_EXTENSION_LENGTH:
            cleaned = f"{cleaned[: MAX_FILENAME_LENGTH - len(ext)]}{ext}"
        else:
            cleaned = cleaned[:MAX_FILENAME_LENGTH]

    return cleaned or DEFAULT_UPLOAD_FILENAME
