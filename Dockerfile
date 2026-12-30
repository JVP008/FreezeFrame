FROM node:26-bookworm-slim AS frontend
WORKDIR /app/web
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
COPY contracts/merchant.csv contracts/transfers.csv /app/contracts/
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_HOSTED_DEMO=1
RUN npm run build

FROM python:3.13-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FREEZEFRAME_DB=/data/demo.duckdb
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt
COPY api/ api/
COPY contracts/ contracts/
COPY data_tools/ data_tools/
COPY evaluation/ evaluation/
COPY --from=frontend /app/web/out web/out
EXPOSE 8080
CMD ["sh", "-c", "exec python -m uvicorn api.app.hosted:create_app --factory --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --no-access-log"]
