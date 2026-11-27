import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
	root: here("player"),
	base: "./",
	plugins: [react()],
	resolve: { alias: [{ find: "@", replacement: here(".") }] },
	build: { outDir: here("dist/player"), emptyOutDir: true },
});
