import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "path";

// API: uvicorn app.main:app --port 8000 (from backend/). The dev server proxies /api and /ws to it.
// Two pages: the dashboard (index.html) and the phone app (mobile.html, served at /app).
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: { input: { main: resolve(__dirname, "index.html"), mobile: resolve(__dirname, "mobile.html") } },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8000", changeOrigin: true },
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
});
