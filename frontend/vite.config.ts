import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base "./" so the built dashboard works from the GitHub Pages subpath.
// Output goes to ../docs (GitHub Pages serves main branch /docs).
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "../docs",
    emptyOutDir: false,
  },
});
