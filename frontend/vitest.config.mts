import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
	resolve: {
		alias: [
			{ find: "@", replacement: fileURLToPath(new URL(".", import.meta.url)) },
		],
	},
	test: {
		include: ["lib/**/*.test.ts", "components/**/*.test.tsx"],
		setupFiles: ["./vitest.setup.ts"],
		coverage: {
			provider: "v8",
			include: ["lib/**", "components/**"],
			exclude: ["**/*.test.*"],
			thresholds: { 100: true },
		},
	},
});
