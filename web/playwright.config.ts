import { defineConfig, devices } from "@playwright/test";

/** SITE is the address of a published site, slash included. Without it, the local build is tested. */
const { SITE, PORT = "4173" } = process.env;
const local = `http://localhost:${PORT}/`;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "line",
  use: { baseURL: SITE ?? local, trace: "retain-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "phone", use: { ...devices["Pixel 7"] } },
    // Working on the site takes one browser. CI has the engines of Firefox and Safari as well.
    ...(process.env.CI
      ? [
          { name: "firefox", use: { ...devices["Desktop Firefox"] } },
          { name: "iphone", use: { ...devices["iPhone 15"] } },
        ]
      : []),
  ],
  webServer: SITE
    ? undefined
    : {
        command: `npm run preview -- --port ${PORT} --strictPort`,
        url: local,
        reuseExistingServer: !process.env.CI,
      },
});
