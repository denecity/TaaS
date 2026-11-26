/**
 * End-to-end smoke test: the built frontend served by a real backend (fresh data dir) with a simulated swarm.
 *
 * Uses the installed Chrome (`channel: "chrome"`), so no browser download is needed. `npm run e2e` builds the frontend
 * first; `./taas.sh check --e2e` runs it after the other gates.
 */
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { defineConfig } from "@playwright/test";

const PORT = Number(process.env.TAAS_E2E_PORT ?? 8799);
const dataDir = process.env.TAAS_E2E_DATA ?? mkdtempSync(path.join(tmpdir(), "taas-e2e-"));

export default defineConfig({
  testDir: "e2e",
  timeout: 180_000,
  expect: { timeout: 15_000 },
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: "chrome",
    headless: true,
    trace: "retain-on-failure",
    launchOptions: { args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] },
  },
  webServer: {
    command: `uv run python -m taas serve --host 127.0.0.1 --port ${PORT}`,
    cwd: path.resolve(import.meta.dirname, ".."),
    url: `http://127.0.0.1:${PORT}/api/health`,
    timeout: 120_000,
    reuseExistingServer: false,
    stdout: "pipe",
    stderr: "pipe",
    env: {
      TAAS_SERVER__DATA_DIR: dataDir,
      TAAS_SERVER__PUBLIC_URL: `http://127.0.0.1:${PORT}`,
      PYTHONUTF8: "1",
    },
  },
});
