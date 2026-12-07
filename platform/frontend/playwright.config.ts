import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "tests",
  workers: 1,
  timeout: 120000,
  retries: 1,
  use: {
    baseURL: "http://127.0.0.1:3099",
    trace: "retain-on-failure",
    launchOptions: {
      executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
      args: ["--disable-dev-shm-usage", "--disable-gpu", "--no-sandbox"],
    },
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1280, height: 800 } } },
    { name: "mobile", use: { viewport: { width: 390, height: 844 } } },
  ],
  webServer: {
    command: "mkdir -p .next/standalone/.next && cp -a .next/static .next/standalone/.next/static && cp -a public .next/standalone/public && PORT=3099 HOSTNAME=127.0.0.1 node .next/standalone/server.js",
    url: "http://127.0.0.1:3099",
    reuseExistingServer: false,
    timeout: 60000,
  },
});
