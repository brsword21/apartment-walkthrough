import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// API_TARGET lets a second dev server point at another API port (e.g. API_TARGET=http://127.0.0.1:4001).
const API = process.env.API_TARGET || "http://127.0.0.1:4000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: API,
        changeOrigin: true,
        ws: true,
      },
      "/gallery": {
        target: API,
        changeOrigin: true,
      },
      "/apt-files": {
        target: API,
        changeOrigin: true,
      },
      "/window-views": {
        target: API,
        changeOrigin: true,
      },
    },
  },
});
