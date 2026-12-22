import { defineConfig, devices } from "@playwright/test";

/** Set it to the address of the live site, slash included, to run the same tests there. */
const site = process.env.SITE;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "line",
  use: { baseURL: site ?? "http://localhost:4173/", trace: "retain-on-failure" },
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
  webServer: site
    ? undefined
    : {
        command: "npm run preview",
        url: "http://localhost:4173",
        reuseExistingServer: !process.env.CI,
      },
});
