import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base must match the nginx `location /finetune/` prefix (see
// gateway/nginx/nginx.conf.j2) and the FastAPI static mount point
// (app/main.py) — otherwise built asset URLs 404 through the proxy.
export default defineConfig({
  base: "/finetune/",
  plugins: [react()],
  server: {
    proxy: {
      "/finetune/api": "http://localhost:8080",
    },
  },
  build: {
    outDir: "dist",
  },
});
