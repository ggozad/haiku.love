import { Monty } from "@pydantic/monty/wasm";
import { afterAll, beforeAll, describe, expect, test, vi } from "vitest";
import type { App, Grants } from "./app";
import { FixtureHost, granted, type Host, HostError } from "./host";
import {
	act,
	HandlerFailed,
	HOST_LIMITS,
	type HostLimits,
	start,
} from "./runtime";

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 2 });
});

afterAll(async () => {
	await pool.close();
});

const NO_HOST = new FixtureHost({});
const NO_CALLS = granted({ data: {}, components: [], handlers: {} }, NO_HOST);

function run(
	source: string,
	grants: Grants = {},
	host: Host = NO_HOST,
	options: { signal?: AbortSignal; limits?: HostLimits } = {},
) {
	const app: App = {
		data: {},
		components: [],
		handlers: { go: source },
		grants,
	};
	return act(
		pool,
		app,
		{ count: 1 },
		"go",
		{ step: 2 },
		granted(app, host),
		options,
	);
}

function failed(result: unknown): HandlerFailed {
	expect(result).toBeInstanceOf(HandlerFailed);
	return result as HandlerFailed;
}

describe("act", () => {
	test("returns the handler's new state", async () => {
		const source =
			"def handle(state, event):\n    return {**state, 'count': state['count'] + event['step']}\n";

		expect(await run(source)).toEqual({ count: 3 });
	});

	test("returns every JSON value of the new state", async () => {
		const source =
			"def handle(state, event):\n    return {'a': None, 'b': True, 'c': 'x', 'd': [1.5, {'e': []}]}\n";

		expect(await run(source)).toEqual({
			a: null,
			b: true,
			c: "x",
			d: [1.5, { e: [] }],
		});
	});

	test("keeps a key named __proto__", async () => {
		const source =
			"def handle(state, event):\n    return {'__proto__': {'x': 1}, 'ok': True}\n";

		const result = await run(source);

		expect(Object.keys(result)).toEqual(["__proto__", "ok"]);
		expect(Object.getPrototypeOf(result)).toBe(Object.prototype);
	});

	test("fails when the new state holds an integer beyond 2**53", async () => {
		const result = failed(
			await run("def handle(state, event):\n    return {'n': -(2**60)}\n"),
		);

		expect(result).toEqual({
			handler: "go",
			kind: "state",
			message:
				"the new state holds an integer beyond ±2**53: -1152921504606846976",
		});
	});

	test("lets an error outside the sandbox through", async () => {
		const broken = {
			checkout: () => Promise.reject(new Error("no worker")),
		} as unknown as Monty;

		await expect(
			act(
				broken,
				{ data: {}, components: [], handlers: { go: "" } },
				{},
				"go",
				{},
				NO_CALLS,
			),
		).rejects.toThrow("no worker");
	});

	test("leaves the given state alone", async () => {
		const state = { count: 1 };
		const source =
			"def handle(state, event):\n    state['count'] = 9\n    return state\n";

		await act(
			pool,
			{ data: {}, components: [], handlers: { go: source } },
			state,
			"go",
			{},
			NO_CALLS,
		);

		expect(state).toEqual({ count: 1 });
	});

	test("fails for an unknown action", async () => {
		const result = await act(
			pool,
			{ data: {}, components: [], handlers: {} },
			{},
			"other",
			{},
			NO_CALLS,
		);

		expect(result).toEqual({
			handler: "other",
			kind: "missing",
			message: "no handler named 'other'",
		});
	});

	test("fails when a handler calls a host function it is not granted", async () => {
		const result = failed(
			await run("def handle(state, event):\n    return {'body': fetch('u')}\n"),
		);

		expect(result.kind).toBe("raised");
		expect(result.message).toContain("NameError");
	});

	test("fails when a handler raises", async () => {
		const result = failed(
			await run("def handle(state, event):\n    return 1 / 0\n"),
		);

		expect(result.kind).toBe("raised");
		expect(result.message).toContain("ZeroDivisionError");
	});

	test("fails on a syntax error", async () => {
		const result = failed(
			await run("def handle(state, event)\n    return state\n"),
		);

		expect(result.kind).toBe("raised");
		expect(result.message).toContain("SyntaxError");
	});

	test("fails when a handler runs too long", async () => {
		const result = failed(
			await run("def handle(state, event):\n    while True:\n        pass\n"),
		);

		expect(result.kind).toBe("raised");
		expect(result.message).toContain("TimeoutError");
	});

	test("fails when a handler allocates too much", async () => {
		const result = failed(
			await run(
				"def handle(state, event):\n    x = [0] * 10**9\n    return state\n",
			),
		);

		expect(result.kind).toBe("raised");
		expect(result.message).toContain("MemoryError");
	});

	test.each([
		"[1]",
		"{1: 2}",
		"{'a': (1, 2)}",
		"{'a': {1, 2}}",
		"{'a': float('nan')}",
		"{'a': [float('nan')]}",
	])("fails when the new state is %s", async (value) => {
		const result = failed(
			await run(`def handle(state, event):\n    return ${value}\n`),
		);

		expect(result.kind).toBe("state");
	});
});

/** A host whose fetch answers when told to, recording each URL it is asked for. */
function held() {
	const asked: string[] = [];
	const answers: ((body: string) => void)[] = [];
	const host = fetching((url) => {
		asked.push(url);
		return new Promise((resolve) => answers.push(resolve));
	});
	return { host, asked, answers };
}

const FETCH = { fetch: ["https://a.example"] };

function fetching(fetch: Host["fetch"]): Host {
	const host = new FixtureHost({});
	host.fetch = fetch;
	return host;
}

describe("act's host functions", () => {
	test("returns each call's value into the handler", async () => {
		const host = new FixtureHost({
			files: { "a.txt": "one" },
			responses: { "https://a.example/x": "body" },
			completions: ["reply"],
		});
		const source =
			"def handle(state, event):\n" +
			"    write_file('b.txt', read_file('a.txt') + '!')\n" +
			"    return {'b': read_file('b.txt'), 'f': fetch('https://a.example/x'), 'c': complete('hi')}\n";

		const result = await run(
			source,
			{ files: true, fetch: ["https://a.example"], complete: true },
			host,
		);

		expect(result).toEqual({ b: "one!", f: "body", c: "reply" });
		expect(host.files["b.txt"]).toBe("one!");
		expect(host.prompts).toEqual(["hi"]);
	});

	test("raises a host error in the handler as its Python exception", async () => {
		const source =
			"def handle(state, event):\n" +
			"    try:\n" +
			"        fetch('https://b.example')\n" +
			"    except PermissionError as error:\n" +
			"        return {'caught': str(error)}\n";

		expect(await run(source, FETCH)).toEqual({
			caught: "https://b.example: not an origin the app is granted",
		});
	});

	test("raises any other error of the host as a RuntimeError", async () => {
		const host = fetching(() => Promise.reject(new Error("broken")));

		const result = failed(
			await run(
				"def handle(state, event):\n    return {'b': fetch('https://a.example')}\n",
				FETCH,
				host,
			),
		);

		expect(result.message).toBe("RuntimeError: broken");
	});

	test("raises NameError for a name that is no host function", async () => {
		const result = failed(
			await run("def handle(state, event):\n    return {'x': launch()}\n"),
		);

		expect(result.message).toContain("NameError");
		expect(result.message).toContain("launch");
	});

	test("raises TimeoutError in the handler when a call takes too long", async () => {
		const { host } = held();
		const source =
			"def handle(state, event):\n" +
			"    try:\n" +
			"        fetch('https://a.example')\n" +
			"    except TimeoutError as error:\n" +
			"        return {'late': str(error)}\n";

		const result = await run(source, FETCH, host, {
			limits: { calls: { ...HOST_LIMITS.calls, fetch: 0.05 }, handler: 10 },
		});

		expect(result).toEqual({ late: "fetch took longer than 0.05 s" });
	});

	test("raises TimeoutError once the handler's own budget is spent", async () => {
		const { host, answers } = held();
		const source =
			"def handle(state, event):\n" +
			"    fetch('https://a.example')\n" +
			"    return {'n': fetch('https://a.example')}\n";
		const answering = setInterval(() => {
			for (const answer of answers.splice(0)) answer("ok");
		}, 40);

		const result = failed(
			await run(source, FETCH, host, {
				limits: { calls: HOST_LIMITS.calls, handler: 0.06 },
			}),
		);
		clearInterval(answering);

		expect(result.message).toBe(
			"TimeoutError: the handler took longer than 0.06 s",
		);
	});

	test("makes no further call once stopped", async () => {
		const { host, asked, answers } = held();
		const stop = new AbortController();
		const source =
			"def handle(state, event):\n" +
			"    fetch('https://a.example/1')\n" +
			"    return {'n': fetch('https://a.example/2')}\n";

		const running = run(source, FETCH, host, { signal: stop.signal });
		await vi.waitFor(() => expect(asked).toHaveLength(1));
		stop.abort();
		answers[0]("ok");

		expect(failed(await running)).toEqual({
			handler: "go",
			kind: "raised",
			message: "the app stopped",
		});
		expect(asked).toEqual(["https://a.example/1"]);
	});

	test("makes no further call once stopped between calls", async () => {
		const stop = new AbortController();
		const asked: string[] = [];
		const host = fetching(async (url) => {
			asked.push(url);
			stop.abort();
			return "ok";
		});
		const source =
			"def handle(state, event):\n" +
			"    fetch('https://a.example/1')\n" +
			"    return {'n': fetch('https://a.example/2')}\n";

		const result = await run(source, FETCH, host, { signal: stop.signal });

		expect(failed(result).message).toBe("the app stopped");
		expect(asked).toEqual(["https://a.example/1"]);
	});

	test("calls nothing when stopped before it starts", async () => {
		const { host, asked } = held();
		const stop = new AbortController();
		stop.abort();

		const result = await run(
			"def handle(state, event):\n    return {'n': fetch('https://a.example')}\n",
			FETCH,
			host,
			{ signal: stop.signal },
		);

		expect(failed(result).message).toBe("the app stopped");
		expect(asked).toEqual([]);
	});

	test("binds keyword arguments by name, as Python does", async () => {
		const host = new FixtureHost({});
		const source =
			"def handle(state, event):\n" +
			"    write_file('a.txt', content='one')\n" +
			"    return {'a': read_file(path='a.txt')}\n";

		expect(await run(source, { files: true }, host)).toEqual({ a: "one" });
	});

	test.each([
		["read_file()", "read_file() takes 1 arguments: path"],
		["read_file('a', 'b')", "read_file() takes 1 arguments: path"],
		["write_file('a.txt')", "write_file() takes 2 arguments: path, content"],
		[
			"read_file(name='a.txt')",
			"read_file() got an unexpected keyword argument 'name'",
		],
		[
			"read_file('a.txt', path='b.txt')",
			"read_file() got an unexpected keyword argument 'path'",
		],
	])("raises TypeError for %s", async (call, message) => {
		const result = failed(
			await run(`def handle(state, event):\n    return {'x': ${call}}\n`, {
				files: true,
			}),
		);

		expect(result.message).toBe(`TypeError: ${message}`);
	});

	test("raises NameError for an undefined name that is only read", async () => {
		const result = failed(
			await run("def handle(state, event):\n    return {'x': launcher}\n"),
		);

		expect(result.message).toContain("NameError");
	});

	test("starts no host call once the handler's budget is spent", async () => {
		const host = new FixtureHost({});
		const source =
			"def handle(state, event):\n" +
			"    try:\n" +
			"        write_file('a.txt', 'x')\n" +
			"    except TimeoutError as error:\n" +
			"        return {'late': str(error)}\n";

		const result = await run(source, { files: true }, host, {
			limits: { calls: HOST_LIMITS.calls, handler: 0 },
		});

		expect(result).toEqual({ late: "the handler took longer than 0 s" });
		expect(host.files).toEqual({});
	});

	test("raises TimeoutError in the handler for a sleep past its budget", async () => {
		const source =
			"import time\ndef handle(state, event):\n" +
			"    try:\n" +
			"        time.sleep(5)\n" +
			"    except TimeoutError as error:\n" +
			"        return {'late': str(error)}\n";

		const result = await run(source, {}, NO_HOST, {
			limits: { calls: HOST_LIMITS.calls, handler: 0.05 },
		});

		expect(result).toEqual({ late: "the handler took longer than 0.05 s" });
	});

	test("sleeps within the handler's budget", async () => {
		const source =
			"import time\ndef handle(state, event):\n    time.sleep(0.01)\n    return {'slept': True}\n";

		expect(await run(source)).toEqual({ slept: true });
	});

	test("stops a sleep once stopped", async () => {
		const stop = new AbortController();
		const source =
			"import time\ndef handle(state, event):\n    time.sleep(5)\n    return state\n";

		const running = run(source, {}, NO_HOST, { signal: stop.signal });
		setTimeout(() => stop.abort(), 20);

		expect(failed(await running).message).toBe("the app stopped");
	});

	test("calls a host function through another name, as Python does", async () => {
		const host = new FixtureHost({ files: { "a.txt": "one" } });
		const source =
			"def handle(state, event):\n    read = read_file\n    return {'a': read('a.txt')}\n";

		expect(await run(source, { files: true }, host)).toEqual({ a: "one" });
	});

	test("lets go of the stop signal once a call times out", async () => {
		const { host } = held();
		const stop = new AbortController();
		const added = vi.spyOn(stop.signal, "addEventListener");
		const removed = vi.spyOn(stop.signal, "removeEventListener");

		await run(
			"def handle(state, event):\n    return {'b': fetch('https://a.example')}\n",
			FETCH,
			host,
			{
				signal: stop.signal,
				limits: { calls: { ...HOST_LIMITS.calls, fetch: 0.02 }, handler: 10 },
			},
		);

		expect(added).toHaveBeenCalledTimes(1);
		expect(removed).toHaveBeenCalledTimes(1);
	});

	test("HostError names the Python exception", () => {
		expect(new HostError("OSError", "x").name).toBe("OSError");
	});
});

describe("act's files", () => {
	const FILES = { files: true };

	test("reads and writes the app's files with pathlib", async () => {
		const host = new FixtureHost({ files: { "in.txt": "a\nb\n" } });
		const source =
			"from pathlib import Path\n" +
			"def handle(state, event):\n" +
			"    lines = Path('/files/in.txt').read_text().splitlines()\n" +
			"    Path('/files/out.txt').write_text(str(len(lines)))\n" +
			"    names = [p.name for p in Path('/files').iterdir()]\n" +
			"    return {'names': names, 'there': Path('/files/out.txt').exists()}\n";

		expect(await run(source, FILES, host)).toEqual({
			names: ["in.txt", "out.txt"],
			there: true,
		});
		expect(host.files).toEqual({ "in.txt": "a\nb\n", "out.txt": "2" });
	});

	test("reads and writes the app's files with open", async () => {
		const host = new FixtureHost({ files: { "log.txt": "one\n" } });
		const source =
			"def handle(state, event):\n" +
			"    with open('/files/log.txt', 'a') as f:\n" +
			"        f.write('two\\n')\n" +
			"        f.write('three\\n')\n" +
			"    with open('/files/log.txt') as f:\n" +
			"        lines = [line.strip() for line in f]\n" +
			"    with open('/files/copy.txt', 'w') as f:\n" +
			"        f.write('|'.join(lines))\n" +
			"    return {'lines': lines}\n";

		expect(await run(source, FILES, host)).toEqual({
			lines: ["one", "two", "three"],
		});
		expect(host.files).toEqual({
			"log.txt": "one\ntwo\nthree\n",
			"copy.txt": "one|two|three",
		});
	});

	test("raises FileNotFoundError in the handler for a missing file", async () => {
		const source =
			"def handle(state, event):\n" +
			"    try:\n" +
			"        open('/files/none.txt').read()\n" +
			"    except FileNotFoundError:\n" +
			"        return {'missing': True}\n";

		expect(await run(source, FILES, new FixtureHost({}))).toEqual({
			missing: true,
		});
	});

	test("fails a handler that opens a file outside its directory", async () => {
		const source =
			"def handle(state, event):\n    open('notes.txt').read()\n    return state\n";

		const result = failed(await run(source, FILES, new FixtureHost({})));

		expect(result.message).toBe(
			"PermissionError: Permission denied: '/notes.txt'",
		);
	});

	test("records a path call outside the contract made without the grant", async () => {
		const refused: string[] = [];
		const app: App = {
			data: {},
			components: [],
			handlers: {
				go: "from pathlib import Path\ndef handle(state, event):\n    try:\n        Path('/files/a.txt').read_bytes()\n    except PermissionError:\n        return {'refused': True}\n",
			},
		};

		const result = await act(
			pool,
			app,
			{},
			"go",
			{},
			granted(app, new FixtureHost({}), refused),
		);

		expect(result).toEqual({ refused: true });
		expect(refused).toEqual(["files: not granted"]);
	});

	test("raises TimeoutError in the handler when a file call takes too long", async () => {
		const host = new FixtureHost({});
		host.read_file = () => new Promise(() => {});
		const source =
			"def handle(state, event):\n" +
			"    try:\n" +
			"        open('/files/a.txt').read()\n" +
			"    except TimeoutError as error:\n" +
			"        return {'late': str(error)}\n";

		const result = await run(source, FILES, host, {
			limits: { calls: { ...HOST_LIMITS.calls, files: 0.05 }, handler: 10 },
		});

		expect(result).toEqual({ late: "files took longer than 0.05 s" });
	});

	test("starts no file call once the handler's budget is spent", async () => {
		const host = new FixtureHost({});
		const source =
			"from pathlib import Path\n" +
			"def handle(state, event):\n" +
			"    try:\n" +
			"        Path('/files/a.txt').write_text('x')\n" +
			"    except TimeoutError as error:\n" +
			"        return {'late': str(error)}\n";

		const result = await run(source, FILES, host, {
			limits: { calls: HOST_LIMITS.calls, handler: 0 },
		});

		expect(result).toEqual({ late: "the handler took longer than 0 s" });
		expect(host.files).toEqual({});
	});

	test("bounds a file call by the handler's budget when that is shorter", async () => {
		const host = new FixtureHost({});
		host.read_file = () => new Promise(() => {});
		const source =
			"def handle(state, event):\n" +
			"    try:\n" +
			"        open('/files/a.txt').read()\n" +
			"    except TimeoutError as error:\n" +
			"        return {'late': str(error)}\n";

		const result = await run(source, FILES, host, {
			limits: { calls: HOST_LIMITS.calls, handler: 0.05 },
		});

		expect(result).toEqual({ late: "the handler took longer than 0.05 s" });
	});

	test("makes no further file call once stopped", async () => {
		const stop = new AbortController();
		const host = new FixtureHost({});
		host.read_file = () => {
			stop.abort();
			return new Promise(() => {});
		};
		const source =
			"def handle(state, event):\n    open('/files/a.txt').read()\n    return state\n";

		const result = failed(
			await run(source, FILES, host, { signal: stop.signal }),
		);

		expect(result.message).toBe("the app stopped");
	});
});

describe("start", () => {
	const starting = (hook?: string): App => ({
		data: { count: 1 },
		components: [],
		handlers: {},
		grants: { files: true },
		files: { "log.txt": "one" },
		...(hook && { hooks: { start: hook } }),
	});
	const begin = (app: App, signal?: AbortSignal) =>
		start(pool, app, granted(app, new FixtureHost({})), { signal });

	test("runs the hook on the initial data with an empty event and the app's host", async () => {
		const app = starting(
			"def handle(state, event):\n    return {**state, 'event': event, 'log': read_file('log.txt')}\n",
		);

		expect(await begin(app)).toEqual({ count: 1, event: {}, log: "one" });
	});

	test("gives the initial data when the app has no hook", async () => {
		expect(await begin(starting())).toEqual({ count: 1 });
	});

	test("names the hook when it fails", async () => {
		const app = starting("def handle(state, event):\n    return 1\n");

		expect(failed(await begin(app))).toMatchObject({
			handler: "hooks.start",
			kind: "state",
		});
	});

	test("stops once the signal aborts", async () => {
		const app = starting(
			"import time\ndef handle(state, event):\n    time.sleep(5)\n    return state\n",
		);
		const stopping = new AbortController();

		const started = begin(app, stopping.signal);
		setTimeout(() => stopping.abort(), 50);

		expect(failed(await started).message).toBe("the app stopped");
	});
});
