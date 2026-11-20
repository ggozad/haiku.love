import { describe, expect, test } from "vitest";
import { listApps } from "./apps";

const ROOT = new URL("../../", import.meta.url);

describe("listApps", () => {
	const apps = listApps(ROOT);

	test("lists each eval case's reference app, in case order", () => {
		const evals = apps.filter((listed) => listed.group === "eval");

		expect(evals).toHaveLength(23);
		expect(evals[0].name).toBe("counter");
		expect(evals[0].app.data).toEqual({ count: 0 });
	});

	test("gives a reference app the grants of its case", () => {
		const weather = apps.find(
			(listed) => listed.group === "eval" && listed.name === "weather",
		);

		expect(weather?.grants).toEqual(["fetch"]);
	});

	test("gives an app without grants none", () => {
		expect(apps[0].grants).toEqual([]);
	});

	test("lists the shared test apps with their grants", () => {
		const tests = apps.filter((listed) => listed.group === "test");

		expect(tests.map((listed) => listed.name)).toEqual([
			"counter",
			"notes",
			"signup",
			"summary",
			"todo",
			"weather",
		]);
		expect(tests.find((listed) => listed.name === "notes")?.grants).toEqual([
			"read_file",
			"write_file",
		]);
	});
});
