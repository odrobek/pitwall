import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "site",
    emptyOutDir: true,
    rolldownOptions: {
      output: {
        entryFileNames: "app.js",
        assetFileNames: "style[extname]",
      },
    },
  },
});
