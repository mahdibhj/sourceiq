import path from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  // Next.js resolves the string-shorthand `plugins: ["@tailwindcss/postcss"]`
  // in postcss.config.mjs itself; plain Vite (which Vitest uses) doesn't, and
  // errors trying to load it for any imported .css (e.g. @xyflow/react's
  // stylesheet). Tests don't need real CSS output, so skip postcss entirely.
  css: {
    postcss: { plugins: [] },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./vitest.setup.ts"],
    exclude: ["node_modules/**", "e2e/**"],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "."),
    },
  },
});
