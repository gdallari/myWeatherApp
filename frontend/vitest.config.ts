import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": "/src" } },
  test: {
    environment: "jsdom",
    // Browser tests in e2e/ run with Playwright (make gates-ui), not Vitest.
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["./src/test-setup.ts"],
    coverage: {
      enabled: true,
      provider: "v8",
      reporter: ["text-summary"],
      include: ["src/**/*.{ts,tsx}"],
      // Not the app's own logic: shadcn components and helper, entry point, test files.
      exclude: [
        "src/components/ui/**",
        "src/lib/utils.ts",
        "src/main.tsx",
        "src/test-setup.ts",
        "src/vite-env.d.ts",
        "src/**/*.test.{ts,tsx}",
      ],
      // Same number as coverage_min in factory/factory.toml.
      thresholds: { lines: 80 },
    },
  },
});
