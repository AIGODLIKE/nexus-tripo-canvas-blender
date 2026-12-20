/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/**
 * Rewrites @xyflow/system's developer console hint string so static resource
 * scanners do not treat the template literal path as a missing runtime asset.
 */
function sanitizeXyflowDevHint(): Plugin {
  return {
    name: "sanitize-xyflow-dev-hint",
    transform(code: string, id: string) {
      if (id.includes("@xyflow") && code.includes("Please import '@xyflow/")) {
        return {
          code: code
            .replaceAll("Please import '@xyflow/", "Please load @xyflow ")
            .replaceAll("/dist/style.css'", " stylesheet"),
          map: null,
        };
      }
      return null;
    },
  };
}

export default defineConfig({
  base: "./",
  plugins: [react(), sanitizeXyflowDevHint()],
  build: {
    outDir: "../web",
    emptyOutDir: false,
    sourcemap: false,
    cssCodeSplit: false,
    assetsDir: "assets",
    rollupOptions: {
      output: {
        entryFileNames: "assets/app.js",
        chunkFileNames: "assets/[name].js",
        assetFileNames: "assets/[name][extname]",
        manualChunks(id) {
          if (id.includes("node_modules/three")) {
            return "vendor-three";
          }
          if (id.includes("node_modules/@xyflow")) {
            return "vendor-xyflow";
          }
          if (id.includes("node_modules/react") || id.includes("node_modules/scheduler")) {
            return "vendor-react";
          }
          if (id.includes("node_modules/lucide-react")) {
            return "vendor-icons";
          }
          return undefined;
        },
      },
    },
  },
});
