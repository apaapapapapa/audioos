import solid from "@solidjs/vite-plugin";
import { defineConfig } from "vite-plus";

const proxy = { "/api": "http://127.0.0.1:8787" };

export default defineConfig({
  root: "web",
  plugins: [solid()],
  server: { proxy },
  preview: { proxy },
  lint: { options: { typeAware: true, typeCheck: true } },
  fmt: { ignorePatterns: ["web/dist/**", "target/**", "pnpm-lock.yaml"] },
});
