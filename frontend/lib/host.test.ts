import type { MontyFileHandle } from "@pydantic/monty/wasm";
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

describe("an app's files", () => {
	const FILES: Grants = { files: true };
	const as = <T>(call: Promise<T>) => call;

	/** A fixture host counting its reads and failing the writes `failing` names. */
	class Counting extends FixtureHost {
		reads = 0;
		failing = new Set<string>();
		async read_file(path: string) {
			this.reads += 1;
			return super.read_file(path);
		}
		async write_file(path: string, content: string) {
			if (this.failing.has(path))
				throw new HostError("OSError", "the store is away");
			return super.write_file(path, content);
		}
	}

	function files(
		host: FixtureHost,
		starting?: Record<string, string>,
		grants = FILES,
		refused: string[] = [],
	) {
		const answer = granted(app(grants, starting), host, refused).files();
		return (name: string, ...args: unknown[]) => answer(name, args, as);
	}

	test("reads the written and starting files", async () => {
		const call = files(new FixtureHost({ files: { "a.txt": "written" } }), {
			"b.txt": "start",
		});

		expect(await call("Path.read_text", "/files/a.txt")).toBe("written");
		expect(await call("Path.read_text", "/files/b.txt")).toBe("start");
	});

	test("raises FileNotFoundError for a missing file", async () => {
		const call = files(new FixtureHost({}));

		const error = await raised(call("Path.read_text", "/files/a.txt"));

		expect([error.name, error.message]).toEqual([
			"FileNotFoundError",
			"/files/a.txt",
		]);
	});

	test("write_text replaces a file and counts code points", async () => {
		const host = new FixtureHost({ files: { "a.txt": "old" } });
		const call = files(host);

		expect(await call("Path.write_text", "/files/a.txt", "né😀")).toBe(3);
		expect(host.files).toEqual({ "a.txt": "né😀" });
	});

	test("append_text appends to a starting file and creates a missing one", async () => {
		const host = new FixtureHost({});
		const call = files(host, { "log.txt": "one\n" });

		expect(await call("Path.append_text", "/files/log.txt", "two\n")).toBe(4);
		expect(await call("Path.append_text", "/files/log.txt", "é")).toBe(1);
		expect(await call("Path.append_text", "/files/new.txt", "x")).toBe(1);
		expect(host.files).toEqual({ "log.txt": "one\ntwo\né", "new.txt": "x" });
	});

	test("iterdir lists the starting and written files in order", async () => {
		const host = new FixtureHost({ files: { "c.txt": "", "a.txt": "" } });
		const call = files(host, { "b.txt": "" });

		expect(await call("Path.iterdir", "/files")).toEqual([
			"/files/a.txt",
			"/files/b.txt",
			"/files/c.txt",
		]);
	});

	test("iterdir on a file raises NotADirectoryError", async () => {
		const call = files(new FixtureHost({ files: { "a.txt": "" } }));

		const error = await raised(call("Path.iterdir", "/files/a.txt"));

		expect(error.name).toBe("NotADirectoryError");
	});

	test("exists sees the directory and its files", async () => {
		const call = files(new FixtureHost({ files: { "a.txt": "" } }), {
			"b.txt": "",
		});

		expect(await call("Path.exists", "/files")).toBe(true);
		expect(await call("Path.exists", "/files/a.txt")).toBe(true);
		expect(await call("Path.exists", "/files/b.txt")).toBe(true);
		expect(await call("Path.exists", "/files/c.txt")).toBe(false);
	});

	test("is_file and is_dir tell the files from the directory", async () => {
		const call = files(new FixtureHost({ files: { "a.txt": "" } }), {
			"b.txt": "",
		});

		expect(await call("Path.is_dir", "/files")).toBe(true);
		expect(await call("Path.is_file", "/files")).toBe(false);
		expect(await call("Path.is_file", "/files/a.txt")).toBe(true);
		expect(await call("Path.is_file", "/files/b.txt")).toBe(true);
		expect(await call("Path.is_file", "/files/c.txt")).toBe(false);
		expect(await call("Path.is_dir", "/files/a.txt")).toBe(false);
	});

	test("open for reading needs the file", async () => {
		const host = new FixtureHost({});
		const call = files(host, { "a.txt": "x" });

		const handle = (await call("open", "/files/a.txt", "r")) as MontyFileHandle;

		expect([handle.path, handle.mode]).toEqual(["/files/a.txt", "r"]);
		expect((await raised(call("open", "/files/b.txt", "r"))).name).toBe(
			"FileNotFoundError",
		);
		expect(host.files).toEqual({});
	});

	test("open for writing empties or creates the file", async () => {
		const host = new FixtureHost({ files: { "a.txt": "old" } });
		const call = files(host);

		await call("open", "/files/a.txt", "w");
		await call("open", "/files/b.txt", "w");

		expect(host.files).toEqual({ "a.txt": "", "b.txt": "" });
	});

	test("open for appending keeps the file or creates it empty", async () => {
		const host = new FixtureHost({ files: { "a.txt": "kept" } });
		const call = files(host, { "s.txt": "start" });

		await call("open", "/files/a.txt", "a");
		await call("open", "/files/s.txt", "a");
		await call("open", "/files/new.txt", "a");

		expect(host.files).toEqual({
			"a.txt": "kept",
			"s.txt": "start",
			"new.txt": "",
		});
	});

	test.each(["rb", "wb", "r+", "w+", "x"])(
		"open refuses the mode %s",
		async (mode) => {
			const host = new FixtureHost({ files: { "a.txt": "x" } });

			const error = await raised(files(host)("open", "/files/a.txt", mode));

			expect(error.name).toBe("PermissionError");
			expect(host.files).toEqual({ "a.txt": "x" });
		},
	);

	test.each([
		["Path.read_text", "/files/a.txt"],
		["Path.write_text", "/files/a.txt", "x"],
		["Path.append_text", "/files/a.txt", "x"],
		["Path.iterdir", "/files"],
		["Path.exists", "/files/a.txt"],
		["open", "/files/a.txt", "r"],
	])(
		"refuses %s without the files grant, and records it",
		async (name, ...args) => {
			const refused: string[] = [];
			const call = files(
				new FixtureHost({ files: { "a.txt": "x" } }),
				{},
				{},
				refused,
			);

			const error = await raised(call(name, ...args));

			expect([error.name, error.message]).toEqual([
				"PermissionError",
				`Permission denied: '${args[0]}'`,
			]);
			expect(refused).toEqual(["files: not granted"]);
		},
	);

	test.each([
		"/notes.txt",
		"/files/sub/a.txt",
		"/files/.hidden",
		"/files/../a.txt",
		"/",
	])("refuses %s, which is not an app file, and records it", async (path) => {
		const refused: string[] = [];
		const call = files(new FixtureHost({}), {}, FILES, refused);

		expect((await raised(call("Path.read_text", path))).name).toBe(
			"PermissionError",
		);
		expect(refused).toEqual([`files: ${path} is not an app file`]);
	});

	test.each(["Path.unlink", "Path.read_bytes"])(
		"refuses %s, which is outside the contract, recording it only without the grant",
		async (name) => {
			const refused: string[] = [];
			const ungranted = files(new FixtureHost({}), {}, {}, refused);
			const allowed = files(new FixtureHost({}), {}, FILES, refused);

			expect((await raised(ungranted(name, "/files/a.txt"))).message).toBe(
				"Permission denied: '/files/a.txt'",
			);
			expect((await raised(allowed(name, "/files/a.txt"))).message).toBe(
				"Permission denied: '/files/a.txt'",
			);
			expect(refused).toEqual(["files: not granted"]);
		},
	);

	test("reads each file from the host once in a run, and sees its own writes", async () => {
		const host = new Counting({ files: { "a.txt": "one" } });
		const call = files(host);

		await call("Path.read_text", "/files/a.txt");
		await call("Path.append_text", "/files/a.txt", "two");
		await call("open", "/files/a.txt", "a");

		expect(await call("Path.read_text", "/files/a.txt")).toBe("onetwo");
		expect(host.reads).toBe(1);
	});

	test("replaces a file without reading it first", async () => {
		const host = new FixtureHost({ files: { "a.txt": "old" } });
		host.read_file = () => Promise.reject(new HostError("OSError", "down"));
		const call = files(host);

		expect(await call("Path.write_text", "/files/a.txt", "new")).toBe(3);
		await call("open", "/files/b.txt", "w");

		expect(host.files).toEqual({ "a.txt": "new", "b.txt": "" });
		expect(await call("Path.read_text", "/files/a.txt")).toBe("new");
	});

	test("keeps a file's stored text when a write to it fails", async () => {
		const host = new Counting({ files: { "a.txt": "one" } });
		host.failing.add("a.txt");
		const call = files(host);

		const error = await raised(call("Path.append_text", "/files/a.txt", "two"));

		expect(error.name).toBe("OSError");
		expect(await call("Path.read_text", "/files/a.txt")).toBe("one");
	});

	test("keeps a file's stored text when a write to it times out", async () => {
		const host = new FixtureHost({ files: { "a.txt": "one" } });
		const late = new HostError("TimeoutError", "files took longer than 5 s");
		const answer = granted(app(FILES), host).files();
		let calls = 0;
		// The second host call, the write, times out.
		const timing = <T>(call: Promise<T>) => {
			calls += 1;
			return calls === 2 ? Promise.reject(late) : call;
		};

		await answer("Path.read_text", ["/files/a.txt"], timing);
		const error = await raised(
			answer("Path.write_text", ["/files/a.txt", "two"], timing),
		);

		expect(error).toBe(late);
		expect(await answer("Path.read_text", ["/files/a.txt"], as)).toBe("one");
	});

	test("lets each run read the host afresh", async () => {
		const host = new Counting({ files: { "a.txt": "one" } });
		const calls = granted(app(FILES), host);

		await calls.files()("Path.read_text", ["/files/a.txt"], as);
		await calls.files()("Path.read_text", ["/files/a.txt"], as);

		expect(host.reads).toBe(2);
	});
});
