import { readdirSync, readFileSync } from "node:fs";
import { Monty } from "@pydantic/monty/wasm";
import { afterAll, beforeAll, describe, expect, test } from "vitest";
import { parse } from "yaml";
import { type App, validationErrors } from "./app";

const APPS = new URL("../../tests/apps/", import.meta.url);

const BUTTON = [
	{
		id: "root",
		component: "Button",
		child: "label",
		action: { event: { name: "go" } },
	},
	{ id: "label", component: "Text", text: "Go" },
];
const HANDLE = "def handle(state, event):\n    return state\n";

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 2 });
});

afterAll(async () => {
	await pool.close();
});

describe("validationErrors", () => {
	test.each(readdirSync(APPS).filter((name) => name.endsWith(".yaml")))(
		"finds nothing wrong with %s",
		async (name) => {
			const app = parse(readFileSync(new URL(name, APPS), "utf8")).app;

			expect(await validationErrors(pool, app)).toEqual([]);
		},
	);

	test("reports A2UI errors", async () => {
		const app = {
			data: {},
			components: [{ id: "root", component: "Text", txt: "hi" }],
			handlers: {},
		};

		const errors = await validationErrors(pool, app);

		expect(errors.length).toBeGreaterThan(0);
		for (const error of errors) expect(error).toMatch(/^A2UI: /);
	});

	test("reports an action without a handler", async () => {
		const app = { data: {}, components: BUTTON, handlers: {} };

		expect(await validationErrors(pool, app)).toEqual([
			"action 'go' has no handler",
		]);
	});

	test("reports a handler with a syntax error", async () => {
		const app = {
			data: {},
			components: BUTTON,
			handlers: { go: "def handle(state, event)\n" },
		};

		const errors = await validationErrors(pool, app);

		expect(errors).toHaveLength(1);
		expect(errors[0]).toMatch(/^handler 'go': SyntaxError/);
	});

	test("reports a handler that does not define handle", async () => {
		const app = { data: {}, components: BUTTON, handlers: { go: "x = 1\n" } };

		const errors = await validationErrors(pool, app);

		expect(errors).toHaveLength(1);
		expect(errors[0]).toMatch(/^handler 'go': NameError/);
	});

	test("finds nothing wrong with a valid app", async () => {
		const app: App = { data: {}, components: BUTTON, handlers: { go: HANDLE } };

		expect(await validationErrors(pool, app)).toEqual([]);
	});

	test("reports a Modal trigger placed elsewhere too", async () => {
		const app = {
			data: {},
			components: [
				{ id: "root", component: "Column", children: ["row", "modal"] },
				{ id: "row", component: "Row", children: ["edit"] },
				{
					id: "edit",
					component: "Button",
					child: "label",
					action: { event: { name: "go" } },
				},
				{ id: "label", component: "Text", text: "Edit" },
				{ id: "modal", component: "Modal", trigger: "edit", content: "body" },
				{ id: "body", component: "Text", text: "Editing" },
			],
			handlers: { go: HANDLE },
		};

		expect(await validationErrors(pool, app)).toEqual([
			"component 'edit' is placed more than once, by row.children[0] and modal.trigger: a component goes in one place. A Modal shows its trigger where the Modal is placed.",
		]);
	});

	test("reports a component with two parents", async () => {
		const app = {
			data: {},
			components: [
				{ id: "root", component: "Column", children: ["a", "b"] },
				{ id: "a", component: "Card", child: "shared" },
				{ id: "b", component: "Card", child: "shared" },
				{ id: "shared", component: "Text", text: "hi" },
			],
			handlers: {},
		};

		expect(await validationErrors(pool, app)).toEqual([
			"component 'shared' is placed more than once, by a.child and b.child: a component goes in one place.",
		]);
	});

	test("checks placement only once A2UI accepts the components", async () => {
		const bad = (id: string) => ({
			id,
			component: "Card",
			child: "shared",
			txt: 1,
		});
		const app = {
			data: {},
			components: [
				{ id: "root", component: "Column", children: ["a", "b"] },
				bad("a"),
				bad("b"),
				{ id: "shared", component: "Text", text: "hi" },
			],
			handlers: {},
		};

		const errors = await validationErrors(pool, app);

		expect(errors.length).toBeGreaterThan(0);
		for (const error of errors) expect(error).toMatch(/^A2UI: /);
	});

	test("reports a malformed action", async () => {
		const app = {
			data: {},
			components: [{ ...BUTTON[0], action: { event: {} } }, BUTTON[1]],
			handlers: {},
		};

		const errors = await validationErrors(pool, app);

		expect(errors.length).toBeGreaterThan(0);
	});

	test("lets an error outside the sandbox through", async () => {
		const broken = {
			checkout: () => Promise.reject(new Error("no worker")),
		} as unknown as Monty;
		const app = { data: {}, components: BUTTON, handlers: { go: HANDLE } };

		await expect(validationErrors(broken, app)).rejects.toThrow("no worker");
	});

	test.each([
		[null, "the app is not an object"],
		[[], "the app is not an object"],
		[
			{ data: {}, components: [], handlers: {}, extra: 1 },
			"the app has an unknown key 'extra'",
		],
		[{ components: [], handlers: {} }, "the app's data is not an object"],
		[
			{ data: [], components: [], handlers: {} },
			"the app's data is not an object",
		],
		[{ data: {}, handlers: {} }, "the app's components are not a list"],
		[
			{ data: {}, components: [1], handlers: {} },
			"the app's components are not a list of objects",
		],
		[{ data: {}, components: [] }, "the app's handlers are not an object"],
		[
			{ data: {}, components: [], handlers: { go: 1 } },
			"handler 'go' is not a string",
		],
	])("reports an app shaped like %j", async (app, error) => {
		expect(await validationErrors(pool, app)).toEqual([error]);
	});
});
