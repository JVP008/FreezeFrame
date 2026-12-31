"""Single-process Railway demo. Local development still uses api.app.main:app."""

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api.app.ingestion import parse_custom_csv
from api.app.main import ROOT, app, get_csv_ingestor
from api.shared.errors import IngestionError

SITE = ROOT / "web" / "out"
DEMOS = {
    name: (ROOT / "contracts" / name).read_text(encoding="utf8").encode()
    for name in ("transfers.csv", "merchant.csv")
}
# Keep the optional fictional payout in sync with MerchantCheck.tsx.
DEMOS["merchant-payout.csv"] = DEMOS["merchant.csv"].rstrip() + (
    b"\nM08,SETTLEMENT-01,SELLER-01,2026-01-01T09:08:00Z,720000,INR,2026-01-01T09:08:00Z\n"
)


def parse_demo(data: bytes, *, filename: str, max_bytes: int):
    # Never ingest a caller's own records, even with a known file name.
    fixture = DEMOS.get(filename)
    if fixture is None or data.replace(b"\r\n", b"\n") != fixture:
        raise IngestionError("The public demo accepts only the built-in synthetic examples.")
    return parse_custom_csv(fixture, filename=filename, max_bytes=max_bytes)


def create_app():
    if not all((SITE / name).is_file() for name in ("index.html", "explorer.html", "patterns.html")):
        raise RuntimeError("Build web with NEXT_PUBLIC_HOSTED_DEMO=1 before starting the demo.")
    app.dependency_overrides[get_csv_ingestor] = lambda: parse_demo

    @app.get("/explorer", include_in_schema=False)
    def explorer():
        return FileResponse(SITE / "explorer.html")

    @app.get("/patterns", include_in_schema=False)
    def patterns():
        return FileResponse(SITE / "patterns.html")

    app.mount("/", StaticFiles(directory=SITE, html=True), name="site")
    return app
