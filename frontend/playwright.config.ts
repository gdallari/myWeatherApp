import { defineConfig, devices } from "@playwright/test";

// Browser tests against the real app (make gates-ui). Deterministic by construction:
// own ports (never the dev servers'), a throwaway database, one worker, no retries,
// fixed viewport, locale, time zone and reduced motion. A flaky test is a failing test.
const env =
  (globalThis as { process?: { env: Record<string, string | undefined> } })
    .process?.env ?? {};
const frontendPort = Number(env.E2E_FRONTEND_PORT ?? 5273);
const backendPort = Number(env.E2E_BACKEND_PORT ?? 8100);
const baseURL = `http://localhost:${frontendPort}`;

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./e2e-results",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  expect: { timeout: 5_000 },
  reporter: [["list"], ["html", { open: "never", outputFolder: "e2e-report" }]],
  use: {
    baseURL,
    locale: "it-IT",
    timezoneId: "Europe/Rome",
    colorScheme: "light",
    reducedMotion: "reduce",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 800 },
      },
    },
    {
      // Only tests tagged @mobile run on the phone viewport.
      name: "mobile",
      grep: /@mobile/,
      use: { ...devices["Pixel 7"] },
    },
  ],
  webServer: [
    {
      command: `cd ../backend && uv run uvicorn app.main:app --port ${backendPort}`,
      url: `http://127.0.0.1:${backendPort}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `npx vite --port ${frontendPort} --strictPort`,
      url: baseURL,
      env: {
        FRONTEND_PORT: String(frontendPort),
        BACKEND_PORT: String(backendPort),
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
