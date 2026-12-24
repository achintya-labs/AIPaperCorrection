import node from "@astrojs/node";
import react from "@astrojs/react";
import { defineConfig } from "astro/config";

export default defineConfig({
  output: "server",
  // bodySizeLimit is a BUILD-time cap on any request body (default 1 GiB; we pin it so an upgrade can't change it silently). The real
  // per-file limit is the API's MAX_UPLOAD_MB (default 100): the /api proxy streams uploads through, it never buffers them.
  adapter: node({ mode: "standalone", bodySizeLimit: 1024 * 1024 * 1024 }),
  integrations: [react()],
  // Astro's own origin check needs the public hostname at BUILD time. We do the same check in
  // src/middleware.ts (see src/lib/csrf.ts), configured at runtime via ALLOWED_HOSTS, so one image fits all.
  security: { checkOrigin: false },
  server: { host: true, port: 4321 },
});
