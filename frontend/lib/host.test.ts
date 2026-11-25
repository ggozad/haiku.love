import { afterEach, beforeEach, describe, expect, test } from "vitest";
import { FakeBackend } from "../test/backend";
import type { App, Grants } from "./app";
import { Backend } from "./backend";
import { FixtureHost, granted, HostError, SessionHost } from "./host";

function app(grants: Grants = {}, files?: Record<string, string>): App {
	return { data: {}, components: [], handlers: {}, grants, files };
}

async function raised(call: Promise<unknown>): Promise<HostError> {
	const error = await call.then(
		() => undefined,
		(error: unknown) => error,
	);
	expect(error).toBeInstanceOf(HostError);
	return error as HostError;
}

describe("FixtureHost", () => {
	test("starts from the fixture's files and takes writes", async () => {
		const fixture = { files: { "a.txt": "one" } };
		const host = new FixtureHost(fixture);

		await host.write_file("b.txt", "two");

		expect(await host.read_file("a.txt")).toBe("one");
		expect(host.files).toEqual({ "a.txt": "one", "b.txt": "two" });
		expect(fixture.files).toEqual({ "a.txt": "one" });
	});

	test("raises FileNotFoundError for a missing file", async () => {
		const error = await raised(new FixtureHost({}).read_file("a.txt"));

		expect([error.name, error.message]).toEqual(["FileNotFoundError", "a.txt"]);
	});

	test("answers a fetch from the fixture's responses", async () => {
		const host = new FixtureHost({
			responses: { "https://a.example": "body" },
		});

		expect(await host.fetch("https://a.example")).toBe("body");
		const error = await raised(host.fetch("https://b.example"));
		expect([error.name, error.message]).toEqual([
			"ConnectionError",
			"no response for https://b.example",
		]);
	});

	test("answers completions in order, recording each prompt", async () => {
		const host = new FixtureHost({ completions: ["first", "second"] });

		expect(await host.complete("a")).toBe("first");
		expect(await host.complete("b")).toBe("second");
		const error = await raised(host.complete("c"));
		expect([error.name, error.message]).toEqual([
			"RuntimeError",
			"no completion left",
		]);
		expect(host.prompts).toEqual(["a", "b", "c"]);
	});
});

describe("granted", () => {
	test.each([
		["read_file", ["a.txt"]],
		["write_file", ["a.txt", "x"]],
		["list_files", []],
		["fetch", ["https://a.example"]],
		["complete", ["hi"]],
	] as const)(
		"leaves %s undefined when it is not granted, and records the call",
		async (name, args) => {
			const refused: string[] = [];
			const host = granted(app(), new FixtureHost({}), refused);

			const call = host[name]([...args], {});

			const error = await raised(call);
			expect([error.name, error.message]).toEqual([
				"NameError",
				`name '${name}' is not defined`,
			]);
			expect(refused).toEqual([`${name}: not granted`]);
		},
	);

	test("passes granted calls through", async () => {
		const fixture = new FixtureHost({
			responses: { "https://a.example/x": "body" },
			completions: ["reply"],
		});
		const host = granted(
			app({ files: true, fetch: ["https://a.example"], complete: true }),
			fixture,
		);

		await host.write_file(["a.txt", "one"], {});

		expect(await host.read_file(["a.txt"], {})).toBe("one");
		expect(await host.fetch(["https://a.example/x"], {})).toBe("body");
		expect(await host.complete(["hi"], {})).toBe("reply");
	});

	test.each(["https://b.example/x", "ftp://a.example/x", "not a url"])(
		"refuses a fetch of %s outside the granted origins, and records it",
		async (url) => {
			const refused: string[] = [];
			const host = granted(
				app({ fetch: ["https://a.example"] }),
				new FixtureHost({ responses: { [url]: "body" } }),
				refused,
			);

			const error = await raised(host.fetch([url], {}));

			expect([error.name, error.message]).toEqual([
				"PermissionError",
				`${url}: not an origin the app is granted`,
			]);
			expect(refused).toEqual([
				`fetch ${url}: not an origin the app is granted`,
			]);
		},
	);

	test("reads a starting file until a file of its name is written", async () => {
		const host = granted(
			app({ files: true }, { "a.txt": "start" }),
			new FixtureHost({}),
		);

		expect(await host.read_file(["a.txt"], {})).toBe("start");
		await host.write_file(["a.txt", "written"], {});
		expect(await host.read_file(["a.txt"], {})).toBe("written");
	});

	test("lists the written and starting files by name, in order", async () => {
		const host = granted(
			app({ files: true }, { "c.txt": "start", "b.txt": "start" }),
			new FixtureHost({ files: { "b.txt": "stored" } }),
		);

		await host.write_file(["a.txt", "written"], {});

		expect(await host.list_files([], {})).toEqual(["a.txt", "b.txt", "c.txt"]);
	});

	test("still raises for a file that is neither written nor a starting file", async () => {
		const host = granted(app({ files: true }), new FixtureHost({}));

		expect((await raised(host.read_file(["a.txt"], {}))).name).toBe(
			"FileNotFoundError",
		);
	});

	test("refuses an ungranted call whatever its arguments, and records it", async () => {
		const refused: string[] = [];
		const host = granted(app(), new FixtureHost({}), refused);

		const error = await raised(host.fetch([], { nope: 1 }));

		expect(error.name).toBe("NameError");
		expect(refused).toEqual(["fetch: not granted"]);
	});

	test("passes a read's other errors through", async () => {
		const failing = new FixtureHost({});
		failing.read_file = () => Promise.reject(new HostError("OSError", "down"));
		const host = granted(app({ files: true }, { "a.txt": "start" }), failing);

		expect((await raised(host.read_file(["a.txt"], {}))).name).toBe("OSError");
	});
});

describe("SessionHost", () => {
	let backend: FakeBackend;
	let host: SessionHost;

	beforeEach(async () => {
		backend = new FakeBackend();
		await backend.start();
		const session = backend.add({ state: { app_id: "a1" } });
		host = new SessionHost(new Backend(backend.url), session.id, "a1");
	});

	afterEach(async () => {
		await backend.stop();
	});

	test("writes, reads and lists the session's files", async () => {
		expect(await host.write_file("a b.txt", "héllo")).toBeNull();

		expect(await host.read_file("a b.txt")).toBe("héllo");
		expect(await host.list()).toEqual({ "a b.txt": "héllo" });
	});

	test("raises FileNotFoundError for a file the session lacks", async () => {
		const error = await raised(host.read_file("a.txt"));

		expect([error.name, error.message]).toEqual(["FileNotFoundError", "a.txt"]);
	});

	test("raises OSError when the backend refuses a call", async () => {
		const stale = new SessionHost(new Backend(backend.url), "s1", "old");

		const read = await raised(stale.read_file("a.txt"));
		const write = await raised(stale.write_file("a.txt", "x"));

		expect([read.name, read.message]).toEqual([
			"OSError",
			"the session shows another app",
		]);
		expect(write.name).toBe("OSError");
		const list = await raised(stale.list());
		expect([list.name, list.message]).toEqual([
			"OSError",
			"the session shows another app",
		]);
	});

	test("fetches and completes through the backend", async () => {
		backend.pages.set("https://a.example/x", "body");
		backend.replies.set("hi", "hello");

		expect(await host.fetch("https://a.example/x")).toBe("body");
		expect(await host.complete("hi")).toBe("hello");
	});

	test("raises the exception the backend names", async () => {
		const fetched = await raised(host.fetch("https://a.example/nothing"));
		const stale = new SessionHost(new Backend(backend.url), "s1", "old");
		const completed = await raised(stale.complete("hi"));

		expect([fetched.name, fetched.message]).toEqual([
			"ConnectionError",
			"no answer for https://a.example/nothing",
		]);
		expect([completed.name, completed.message]).toEqual([
			"OSError",
			"the session shows another app",
		]);
	});

	test("raises OSError for a backend that answers without naming an exception", async () => {
		const missing = new SessionHost(new Backend(backend.url), "nope", "a1");

		const error = await raised(missing.fetch("https://a.example"));

		expect(error.name).toBe("OSError");
		expect(error.message).toMatch(/no session nope|404/);
	});
});

test("a fixture host lists its files", async () => {
	const host = new FixtureHost({ files: { "a.txt": "one" } });

	expect(await host.list()).toEqual({ "a.txt": "one" });
});
