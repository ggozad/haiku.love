import { Monty } from "@pydantic/monty/wasm";
import { afterAll, beforeAll, describe, expect, test } from "vitest";
import { act, HandlerFailed } from "./runtime";

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 2 });
});

afterAll(async () => {
	await pool.close();
});

function run(source: string) {
	return act(
		pool,
		{ data: {}, components: [], handlers: { go: source } },
		{ count: 1 },
		"go",
		{ step: 2 },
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
		);

		expect(result).toEqual({
			handler: "other",
			kind: "missing",
			message: "no handler named 'other'",
		});
	});

	test("fails when a handler calls a host function", async () => {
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
