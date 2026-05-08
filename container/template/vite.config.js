import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    // Allow any Host header (the ACA preview proxy uses the pool FQDN, and
    // the Studio's reverse-proxy may forward any host). Without this Vite
    // returns a 403 "Blocked request" page since 5.x.
    allowedHosts: true,
    cors: true,
    // HMR over the proxy is unreliable — disable to avoid noisy console errors
    hmr: false,
  },
  // The app is served under /preview/<app-name>/ when proxied through ACA,
  // so emit relative URLs so assets resolve correctly inside the iframe.
  base: "./",
});
