import { defineConfig, devices } from "@playwright/test";

// The whole stack, offline: Open-Meteo is a local fake and AWS points at a dead endpoint.
// Own ports, so a dev stack on 3000/8000-8002 is never reused or disturbed.
const PORTS = { openMeteo: 18090, registry: 18000, weather: 18001, planner: 18002, frontend: 13000 };
const local = (port: number) => `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./tests",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: local(PORTS.frontend),
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Pixel 7"], browserName: "chromium" } }],
  webServer: [
    {
      name: "fake Open-Meteo",
      command: "node tests/stack/fake-open-meteo.mjs",
      url: `${local(PORTS.openMeteo)}/health`,
      env: { PORT: String(PORTS.openMeteo) },
    },
    {
      name: "registry",
      command: "bash tests/stack/start-registry.sh",
      url: `${local(PORTS.registry)}/health`,
      env: { PORT: String(PORTS.registry) },
      timeout: 120_000,
    },
    {
      name: "weather",
      cwd: "../weather-service",
      command: `uv run --quiet uvicorn main:app --host 127.0.0.1 --port ${PORTS.weather}`,
      url: `${local(PORTS.weather)}/health`,
      env: {
        PROVIDER_BASE_URL: local(PORTS.openMeteo),
        PROVIDER_API_KEY: "",
        PROVIDER_TIMEOUT_S: "5",
        PROVIDER_RETRIES: "0",
        PROVIDER_RETRY_BACKOFF_S: "0",
        FORECAST_FRESH_HOURS: "3",
        FORECAST_MAX_STALE_HOURS: "24",
        RETRY_AFTER_S: "60",
      },
      timeout: 120_000,
    },
    {
      name: "planner",
      cwd: "../planner-service",
      command: `uv run --quiet uvicorn main:app --host 127.0.0.1 --port ${PORTS.planner}`,
      url: `${local(PORTS.planner)}/health`,
      env: {
        REGISTRY_URL: local(PORTS.registry),
        WEATHER_URL: local(PORTS.weather),
        REGISTRY_TIMEOUT_S: "5",
        WEATHER_TIMEOUT_S: "20",
      },
      timeout: 120_000,
    },
    {
      name: "frontend",
      // A production build, as deployed; process env wins over any .env.local.
      command: `npm run build && npm run start -- --hostname 127.0.0.1 --port ${PORTS.frontend}`,
      url: local(PORTS.frontend),
      env: {
        REGISTRY_URL: local(PORTS.registry),
        WEATHER_URL: local(PORTS.weather),
        PLANNER_URL: local(PORTS.planner),
      },
      timeout: 300_000,
    },
  ],
});
