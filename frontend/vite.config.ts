import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Ports come from [app] in factory/factory.toml via `make dev-frontend` (defaults 5173 / 8000).
// Read through globalThis so no Node type definitions are needed.
const env =
  (globalThis as { process?: { env: Record<string, string | undefined> } })
    .process?.env ?? {};
const frontendPort = Number(env.FRONTEND_PORT ?? 5173);
const backendPort = Number(env.BACKEND_PORT ?? 8000);

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // "@/..." = src/... (shadcn/ui convention); root-relative so no Node types are needed.
  resolve: { alias: { "@": "/src" } },
  server: {
    port: frontendPort,
    strictPort: true,
    proxy: { "/api": `http://localhost:${backendPort}` },
  },
});
