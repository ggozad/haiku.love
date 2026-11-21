import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";

const SOURCES = ["lib", "components"].flatMap((dir) =>
	readdirSync(new URL(`../${dir}/`, import.meta.url))
		.filter((name) => /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name))
		.map((name) => `${dir}/${name}`),
);

describe("browser support", () => {
	// Safari has no Symbol.asyncDispose, and Node's cannot be removed to test it.
	test.each(SOURCES)("%s has no using declaration", (source) => {
		const text = readFileSync(new URL(`../${source}`, import.meta.url), "utf8");

		expect(text).not.toMatch(/\busing\s+\w+\s*=/);
	});
});
