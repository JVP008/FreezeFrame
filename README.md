# FreezeFrame | FT-04

Follow a suspicious money trail through a graph of bank transfers. The live explorer starts at 09:08 UTC in a fictional case. Select T06 to inspect the ₹6,000 payment from B to C.

[Product requirements](docs/PRD.md) · [Software requirements and API](docs/SRS.md) · [Contribution rules](RULES.md) · [AI instructions](AGENTS.md)

## Team workspace

[Roles](https://github.com/JVP008/FreezeFrame/blob/team-workspace/TEAM_ROLES.md) · [Weekly tasks](https://github.com/JVP008/FreezeFrame/blob/team-workspace/WEEK.md) · [Prompts](https://github.com/JVP008/FreezeFrame/blob/team-workspace/START_PROMPTS.md) · [Handoffs](https://github.com/JVP008/FreezeFrame/blob/team-workspace/STATUS.md)

Keep code and requirements together. Planning notes and handoffs live on [team-workspace](https://github.com/JVP008/FreezeFrame/tree/team-workspace), a separate branch that never merges into main. [Open both checkouts](AGENTS.md) to update a handoff without switching branches.

For Codex, Claude or Antigravity, start with this prompt if the tool does not load AGENTS.md automatically.

```text
I am [name] on day [number]. Read AGENTS.md in this code checkout first.
Follow its team-workspace instructions, read my latest handoff and today's task,
then verify the code before editing. Update only my own log in the notes checkout.
```

## Railway demo

Open the [showcase](https://freezeframe-production.up.railway.app/) or [live explorer](https://freezeframe-production.up.railway.app/explorer). Use fictional data only. This shared prototype stores review notes on the server. The hosted API accepts only the bundled CSV examples and the synthetic IBM sample. Use the local setup below to try other synthetic CSVs.

The root Dockerfile exports Next.js with `NEXT_PUBLIC_HOSTED_DEMO=1` and serves it from FastAPI on the same origin. Run one replica and one Uvicorn worker for DuckDB. Mount a persistent volume at `/data`, set `FREEZEFRAME_DB=/data/demo.duckdb` and `PORT=8080`, and set the service health check to `/health`. The domain targets port 8080. Keep raw datasets and private model artifacts out of the image.

The Foundation workflow tests pull requests without deployment credentials. After those changes reach `main`, a successful push workflow deploys the tested revision using the production project token in the `RAILWAY_TOKEN` Actions secret. Leave native Railway Git autodeploy off to prevent duplicate releases. Roll back with a revert PR, or restore a previous successful deployment in Railway for an urgent demo fix. A code rollback does not restore database contents.

To test the hosted build locally, run `npm ci` in `web`, set `NEXT_PUBLIC_HOSTED_DEMO=1` for `npm run build`, then run `python -m pytest -q tests/hosted_smoke.py` from the repository root with the API dependencies installed. Unset the variable before building the normal local app.

## Run FreezeFrame locally

Use Python 3.13 and Node.js 26 with npm. Start in the repository root. No keys or external database server are needed. Install packages once with internet access.

## Terminal 1 | FastAPI + DuckDB

Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r api/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn api.app.main:app --host 127.0.0.1 --port 8000
```

macOS or Linux

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r api/requirements.txt
python -m uvicorn api.app.main:app --host 127.0.0.1 --port 8000
```

Visit [health](http://127.0.0.1:8000/health) for eight rows or [API documentation](http://127.0.0.1:8000/docs) to inspect the types. Each API start replaces only the demo_transfers table in local_data/demo.duckdb. Use a dedicated demo file.

## Terminal 2 | Next.js

```sh
cd web
npm ci
npm run dev
```

Open [the showcase](http://127.0.0.1:3000) or [the live explorer](http://127.0.0.1:3000/explorer). Use 127.0.0.1 consistently because the API checks the browser origin. On Windows use npm.cmd if PowerShell blocks npm.ps1.

Click T05 and then T06 in the list or graph. T06 should show B to C, INR 6,000 at 09:08 UTC. Six of eight payments are visible. The two later transfers must remain hidden. The explorer sends the synthetic sample to the local upload API and queries the rule detector. Advance to 09:10 to reveal the loop, save a review and export JSON or select Print / PDF. Rewind to 09:08 and check that the return edge and later decision disappear.

Use Merchant check to compare the relay against the six-buyer example from Charu’s data branch. Toggle a fictional seller payout to see a legitimate flow trigger the rule. In Hold simulator, change T06 to ₹7,200 and compare the balances. This separate example never changes the active investigation.

When using Upload CSV, choose a synthetic INR file only. The current UI shows the first 100 ranked cases. Reloading the page starts a new sample session. Return to the same time and method within this session to see the review you saved.

## Try a CSV upload

See [API request and response examples](contracts/api_examples.json) for uploads, investigations, report downloads and replay. Run IDs and review IDs are generated for each session. Use the IDs returned by your own requests.

Run these PowerShell commands in the repository root with the API running. Use synthetic data only. Start a single API process. Uploaded runs persist in the configured DuckDB file across restarts.

```powershell
$api = "http://127.0.0.1:8000/api/v1"
$run = curl.exe -sS -F "file=@contracts/transfers.csv" "$api/runs" | ConvertFrom-Json
$run.counts
Invoke-RestMethod "$api/runs/$($run.run_id)"
```

Use multipart field `file` with a UTF-8 INR CSV up to 10 MiB. The sample returns 202 with eight accepted payments. GET returns the stored run metadata. The separate sample investigation still shows six payments at 09:08 UTC.

`contracts/merchant.csv` is a deterministic fictional merchant example: six distinct INR customer payments arrive at `MERCHANT-01`, which makes one 90% settlement to `SETTLEMENT-01`. Upload it through the same endpoint to check merchant-shaped CSV ingestion; a successful upload reports seven accepted and persisted rows. This fixture demonstrates ingestion only and makes no detector-performance claim.

```powershell
$merchant = curl.exe -sS -F "file=@contracts/merchant.csv" "$api/runs" | ConvertFrom-Json
$merchant.counts
Invoke-RestMethod "$api/runs/$($merchant.run_id)"
```

- `received_rows = valid_rows + duplicate_rows + rejected_rows`. Display `accepted_rows` for saved transfers. It equals `persisted_rows`.
- For invalid CSV content, 422 includes a failed run ID and row details. No transfers from that upload persist. Missing file fields and oversized uploads do not create a run. Check for a run ID before requesting status.
- `window_end` is the latest availability time, including delayed observations. Equal normalized payments with the same ID count once. An explicit observation takes precedence over an equivalent default. Different timestamps for the same ID conflict.
- A 413 response indicates that the file or total multipart request exceeded its limit. The request allows 256 KiB overhead above the file limit.

## Optional configuration

Defaults work without copying anything. To override them, copy root .env.example to .env and web/.env.example to web/.env.local. Set WEB_ORIGIN to the browser origin and NEXT_PUBLIC_API_URL to the API origin, without trailing slashes. Restart both processes and rebuild the web app after changing public variables. Public variables are visible in the browser.

## Reproduce CI

Stop both dev servers first. From the root activate the virtual environment with `.venv\Scripts\Activate.ps1` on Windows or `source .venv/bin/activate` on Unix. Keep the defaults for ports and origins.

```sh
python -m pytest -q
cd web
npm run typecheck
npm run build
npx playwright install chromium
npm test
```

Playwright starts both services and uses a dedicated test database. With Chrome installed, PowerShell users can set `$env:PW_CHANNEL="chrome"` instead of installing Chromium. The workflow in .github/workflows/foundation.yml runs on pushes and pull requests.

## Investigate an uploaded run

The homepage is a static preview. The explorer uses the live backend. The API supports custom CSV ingestion, a rules-only relay detector, review exports and a separate fictional replay. Trained ranking and full graph evaluation remain pending.

With the API running, use the run ID returned by the upload. The following PowerShell commands use the latest available snapshot by default.

```powershell
$api = "http://127.0.0.1:8000/api/v1"
$run = curl.exe -sS -F "file=@contracts/transfers.csv" "$api/runs" | ConvertFrom-Json
$cases = Invoke-RestMethod "$api/runs/$($run.run_id)/cases?as_of=2026-01-01T09:08:00Z"
$caseId = $cases.cases[0].case_id
$url = "$api/runs/$($run.run_id)/cases/$caseId"
Invoke-RestMethod $url
```

Pass an explicit UTC `as_of` when viewing or exporting a historical snapshot. Use `method=rules` or `sender_count`. A request for `model` currently returns the rules fallback with a warning. The fallback identifies bounded two-stage INR relays and links original payment IDs. It does not yet implement the full community, multi-hop or trained model requirements.

```powershell
$body = @{
    as_of = "2026-01-01T09:08:00Z"
    method = "rules"
    decision = "Needs context"
    reason = "Check the merchant settlement records."
} | ConvertTo-Json
$review = Invoke-RestMethod "$url/reviews" -Method Post -ContentType "application/json" -Body $body
Invoke-WebRequest "$url/report?as_of=2026-01-01T09:08:00Z&method=rules&review_id=$($review.review_id)" -OutFile investigation.json
```

The report binds the decision to its evidence and cutoff. A mismatched review returns 409. A report without `review_id` contains the evidence without a decision.

## Compare simulated holds

```powershell
Invoke-RestMethod "$api/replay" -Method Post -ContentType "application/json" -Body '{"onward_amount_paise":720000}'
```

Send `{}` to reset. Optional `hold_times` takes two increasing timezone-aware timestamps within the example ledger. The response shows balances, skipped payments, disputed bounds and proportional estimates. The default holds at 09:05 and 09:09 differ by ₹5,000 disputed and ₹1,000 legitimate at B. The earlier hold assumes the 09:04 complaint, before the automatic 09:08 relay alert. The example does not initiate a hold or establish actual recovery.
