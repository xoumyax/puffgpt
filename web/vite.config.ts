import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  // The page's security rules allow only files from its own address, so nothing is inlined
  build: { assetsInlineLimit: 0, chunkSizeWarningLimit: 900 },
  test: { environment: "jsdom", setupFiles: "src/test/setup.ts", include: ["src/**/*.test.{ts,tsx}"], restoreMocks: true },
});
