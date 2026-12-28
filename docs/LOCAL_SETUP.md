# Run FreezeFrame locally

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

Open [the explorer](http://127.0.0.1:3000). Use 127.0.0.1 consistently because the API checks the browser origin. On Windows use npm.cmd if PowerShell blocks npm.ps1.

Click T05 and then T06 in the list or graph. T06 should show B to C, INR 6,000 at 09:08 UTC. Six of eight payments are visible. The two later transfers must remain hidden. The reasons are sample annotations. Uploads, live detection, replay and evaluation are future work.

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
