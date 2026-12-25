import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "/",
  plugins: [react()],
  server: {
    proxy: {
      "/ask":        "http://localhost:8000",
      "/chat":       "http://localhost:8000",
      "/auth":       "http://localhost:8000",
      "/emails":     "http://localhost:8000",
      "/email":      "http://localhost:8000",
      "/accounts":   "http://localhost:8000",
      "/connect":    "http://localhost:8000",
      "/oauth":      "http://localhost:8000",
      "/status":     "http://localhost:8000",
      "/tasks":      "http://localhost:8000",
      "/events":     "http://localhost:8000",
      "/health":     "http://localhost:8000",
      "/ready":      "http://localhost:8000",
    },
  },
  build: {
    outDir: "../backend/static",
    emptyOutDir: true,
  },
});
