import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = process.env.API_BASE_URL ?? "http://localhost:8000";
const apiPaths = ["/auth", "/requests", "/runs", "/approvals", "/suppliers", "/admin", "/health"];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy: Object.fromEntries(apiPaths.map((path) => [path, api])) },
  test: { environment: "jsdom", setupFiles: "src/test-utils/setup.ts" },
});
