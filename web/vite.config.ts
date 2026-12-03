import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// During dev the SPA runs on :5173 and proxies API calls to the FastAPI backend.
// In production the backend serves the built bundle from web/dist directly.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/healthz": "http://127.0.0.1:8000",
    },
  },
  build: {
    outDir: "dist",
  },
});
