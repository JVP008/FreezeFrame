import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  use: { baseURL: "http://127.0.0.1:3000", channel: process.env.PW_CHANNEL },
  webServer: [
    {
      command: "python -m uvicorn api.app.main:app --host 127.0.0.1 --port 8000",
      cwd: "..",
      url: "http://127.0.0.1:8000/health",
      env: { FREEZEFRAME_DB: "local_data/e2e.duckdb" },
    },
    { command: "npm run start", url: "http://127.0.0.1:3000" },
  ],
});
