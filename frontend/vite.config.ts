import { resolve } from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    // The memory service sends no CORS headers, so the dev server forwards /api to it.
    proxy: {
      "/api": {
        target: process.env.API_TARGET ?? "http://localhost:8000",
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
      // only used to rewind the mock world before a practice job
      "/world": {
        target: process.env.WORLD_TARGET ?? "http://localhost:8802",
        rewrite: (path) => path.replace(/^\/world/, ""),
      },
    },
    fs: { allow: [".."] }, // the practice persona lives in ../data
  },
})
