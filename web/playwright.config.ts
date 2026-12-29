import { defineConfig } from "@playwright/test";

const wide = { viewport: { width: 1440, height: 920 } };
const phone = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 };

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/results",
  fullyParallel: true,
  workers: 4,
  timeout: 20_000,
  expect: { timeout: 8_000 },
  reporter: "list",
  projects: [
    { name: "wide-light", use: { ...wide, colorScheme: "light" } },
    { name: "wide-dark", use: { ...wide, colorScheme: "dark" } },
    { name: "phone-light", use: { ...phone, colorScheme: "light" } },
    { name: "phone-dark", use: { ...phone, colorScheme: "dark" } },
  ],
});
