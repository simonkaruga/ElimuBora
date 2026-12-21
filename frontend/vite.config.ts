import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Public address of the site (no trailing slash), for search results and link previews on WhatsApp.
// Set it when building for production: VITE_SITE_URL=https://www.your-domain.co.ke npm run build
process.env.VITE_SITE_URL = (process.env.VITE_SITE_URL || "").replace(/\/+$/, "");

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: process.env.VITE_API_URL || "http://localhost:8000", changeOrigin: true },
      // made by the API, which knows the site's address and which school websites are published
      "^/(robots\\.txt|sitemap\\.xml|llms\\.txt)$": { target: process.env.VITE_API_URL || "http://localhost:8000", changeOrigin: true,
        rewrite: (p: string) => `/api/public${p}` },
    },
  },
});
