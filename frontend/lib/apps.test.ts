import { describe, expect, test } from "vitest";
import { listApps } from "./apps";

const ROOT = new URL("../../", import.meta.url);

describe("listApps", () => {
	const apps = listApps(ROOT);

	test("lists each eval case's reference app, in case order", () => {
		const evals = apps.filter((listed) => listed.group === "eval");

		expect(evals).toHaveLength(33);
		expect(evals[0].name).toBe("counter");
		expect(evals[0].app.data).toEqual({ count: 0 });
	});

	test("gives each app its fixture, or an empty one", () => {
		const weather = apps.find((listed) => listed.name === "weather");

		expect(weather?.fixture).toEqual({
			responses: { "https://weather.example/Athens": "Sunny, 24°C" },
		});
		expect(apps[0].fixture).toEqual({});
	});

	test("lists the shared test apps", () => {
		const tests = apps.filter((listed) => listed.group === "test");

		expect(tests.map((listed) => listed.name)).toEqual([
			"counter",
			"log",
			"notes",
			"signup",
			"summary",
			"todo",
			"upload",
			"weather",
		]);
		expect(tests.find((listed) => listed.name === "notes")?.app.grants).toEqual(
			{ files: true },
		);
	});
});
