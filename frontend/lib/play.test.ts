import { readdirSync, readFileSync } from "node:fs";
import { Monty } from "@pydantic/monty/wasm";
import { afterAll, beforeAll, describe, expect, test } from "vitest";
import { parse } from "yaml";
import { type App, type Component, MAX_FILE_BYTES } from "./app";
import { type Fixture, FixtureHost, granted, HostError } from "./host";
import { failureText, play as playOn, type Step } from "./play";
import { HandlerFailed } from "./runtime";

const ROOT = new URL("../../", import.meta.url);

function yaml(path: string) {
	return parse(readFileSync(new URL(path, ROOT), "utf8"));
}

interface SharedApp {
	app: App;
	fixture?: Fixture;
	script: Step[];
	state: Record<string, unknown>;
	files?: Record<string, string>;
}

// Every shared app, as tests/test_interaction.py plays them.
const SHARED = readdirSync(new URL("tests/apps/", ROOT))
	.filter((file) => file.endsWith(".yaml"))
	.map((file) => file.slice(0, -".yaml".length))
	.sort();
const shared = (name: string): SharedApp => yaml(`tests/apps/${name}.yaml`);
const COUNTER = shared("counter").app;
const TODO = shared("todo").app;
const SIGNUP = shared("signup").app;

interface Case {
	id: string;
	fixture?: Fixture;
	script: Step[];
	expect: {
		state: Record<string, unknown>;
		files?: Record<string, string>;
		prompts?: string[][];
	};
}

const CASES: Case[] = yaml("evals/cases.yaml");

const HANDLE = "def handle(state, event):\n    return state\n";

function button(action: unknown): Component[] {
	return [
		{ id: "go", component: "Button", child: "go_label", action },
		{ id: "go_label", component: "Text", text: "Go" },
	];
}

/** The value at a JSON pointer, as `lookup` in evals/build.py. */
function lookup(state: unknown, pointer: string): unknown {
	let value = state;
	for (const raw of pointer.slice(1).split("/")) {
		const token = raw.replaceAll("~1", "/").replaceAll("~0", "~");
		value = (value as Record<string, unknown>)[token];
	}
	return value;
}

/** Plays the script on a host with no fixture. */
function play(pool: Monty, app: App, script: Step[]) {
	return playOn(pool, app, script, granted(app, new FixtureHost({})));
}

/** Plays the script on a host with the fixture, as evals/build.py does: the host's files, prompts and refusals with the play. */
async function playFixed(app: App, script: Step[], fixture: Fixture = {}) {
	const host = new FixtureHost(fixture);
	const refused: string[] = [];
	const played = await playOn(pool, app, script, granted(app, host, refused));
	return { played, files: host.files, prompts: host.prompts, refused };
}

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 2 });
});

afterAll(async () => {
	await pool.close();
});

describe("play parity", () => {
	test.each(SHARED)("plays %s as the Python runtime does", async (name) => {
		const { app, fixture, script, state, files = {} } = shared(name);

		const { played, files: written } = await playFixed(app, script, fixture);

		expect(played.failure).toBeUndefined();
		expect(played.state).toEqual(state);
		for (const [path, text] of Object.entries(files)) {
			expect(written[path], path).toBe(text);
		}
	});

	test.each(CASES.map((c) => [c.id, c] as const))(
		"plays the reference app of %s",
		async (id, c) => {
			const app = yaml(`evals/reference/${id}.yaml`);

			const { played, files, prompts, refused } = await playFixed(
				app,
				c.script,
				c.fixture,
			);

			expect(played.failure).toBeUndefined();
			for (const [pointer, value] of Object.entries(c.expect.state)) {
				expect(lookup(played.state, pointer), pointer).toEqual(value);
			}
			for (const [path, text] of Object.entries(c.expect.files ?? {})) {
				expect(files[path], path).toBe(text);
			}
			if (c.expect.prompts) {
				expect(prompts).toHaveLength(c.expect.prompts.length);
				c.expect.prompts.forEach((texts, n) => {
					for (const text of texts) expect(prompts[n]).toContain(text);
				});
			}
			expect(refused).toEqual([]);
		},
	);

	test("records a refused call as the Python runtime does", async () => {
		const app = { ...shared("weather").app, grants: {} };

		const { played, refused } = await playFixed(
			app,
			shared("weather").script,
			shared("weather").fixture,
		);

		expect(played.failure).toMatchObject({ kind: "raised" });
		expect(refused).toEqual(["fetch: not granted"]);
	});
});

describe("play's uploads", () => {
	const UPLOAD = shared("upload");

	test("stores the file and runs the upload's action", async () => {
		const { played, files, prompts } = await playFixed(
			UPLOAD.app,
			[{ upload: "/file", name: "a.txt", content: "text" }],
			UPLOAD.fixture,
		);

		expect(played.failure).toBeUndefined();
		expect(played.state).toEqual({ file: "a.txt", summary: "A short text." });
		expect(files["a.txt"]).toBe("text");
		expect(prompts).toEqual(["Summarize: text"]);
	});

	test("finds no upload bound elsewhere", async () => {
		const { played } = await playFixed(UPLOAD.app, [
			{ upload: "/other", name: "a.txt", content: "x" },
		]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "no FileUpload is bound to '/other'",
		});
	});

	test("stores nothing over the size limit", async () => {
		const { played, files } = await playFixed(UPLOAD.app, [
			{
				upload: "/file",
				name: "a.txt",
				content: "x".repeat(MAX_FILE_BYTES + 1),
			},
		]);

		expect(played.failure).toEqual({
			kind: "rejected",
			step: 0,
			message: `the file is over ${MAX_FILE_BYTES} bytes`,
		});
		expect(files).toEqual({});
	});

	test("fails the step when the file cannot be stored", async () => {
		const app = UPLOAD.app;
		const host = new FixtureHost({});
		host.write_file = () => Promise.reject(new HostError("OSError", "full"));

		const played = await playOn(
			pool,
			app,
			[{ upload: "/file", name: "a.txt", content: "x" }],
			granted(app, host),
		);

		expect(played.failure).toMatchObject({
			handler: "upload",
			message: "OSError: full",
		});
		expect(played.state.file).toBe("");
	});

	test("presses reach buttons only", async () => {
		const { played } = await playFixed(UPLOAD.app, [
			{ press: "summarize", item: 1 },
		]);

		expect(played.failure).toMatchObject({
			message: "'summarize' is sent by 1 component, not 2",
		});
	});
});

describe("play's picks", () => {
	const PLACES = shared("places");

	test("writes the rounded place on the map and runs the action once", async () => {
		const { played } = await playFixed(PLACES.app, [
			{ pick: "/picked", lat: -0.0000001, lng: 1.23456789 },
		]);

		expect(played.failure).toBeUndefined();
		expect(played.state.picked).toEqual({ lat: 0, lng: 1.234568 });
		expect((played.state.places as unknown[]).at(-1)).toEqual({
			lat: 0,
			lng: 1.234568,
		});
		expect(played.state.count).toBe(4);
	});

	test("writes a marker's place and its index in the list", async () => {
		const { played } = await playFixed(PLACES.app, [
			{ pick: "/picked", index: 2 },
		]);

		expect(played.failure).toBeUndefined();
		expect(played.state.picked).toEqual({ lat: 38.25, lng: 21.73, index: 2 });
		expect(
			(played.state.places as { label: string }[]).map(({ label }) => label),
		).toEqual(["Acropolis", "Lost"]);
	});

	test.each([1, 3])("finds no marker at index %i", async (index) => {
		const { played } = await playFixed(PLACES.app, [
			{ pick: "/picked", index },
		]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: `the Map bound to '/picked' has no marker at index ${index}`,
		});
	});

	test.each([
		{ pick: "/picked", lat: 91, lng: 0 },
		{ pick: "/picked", lat: 0, lng: -180.5 },
		{ pick: "/picked", lat: Number.NaN, lng: 0 },
		{ pick: "/picked", lat: 1 },
		{ pick: "/picked", lat: 1, lng: 2, index: 0 },
		{ pick: "/picked" },
		{ pick: "/picked", index: -1 },
		{ pick: "/picked", index: 1.5 },
	])("refuses the pick %j and runs no handler", async (step) => {
		const { played } = await playFixed(PLACES.app, [step as Step]);

		expect(played.failure).toEqual({
			kind: "rejected",
			step: 0,
			message: "a pick gives lat and lng in range, or an index of at least 0",
		});
		expect(played.state.count).toBe(3);
	});

	test("finds no map bound elsewhere", async () => {
		const { played } = await playFixed(PLACES.app, [
			{ pick: "/other", lat: 1, lng: 2 },
		]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "no Map is bound to '/other'",
		});
	});

	test("reaches a map bound relative to a list item", async () => {
		const app: App = {
			data: {
				trips: [
					{ places: [], picked: null },
					{ places: [{ lat: 1, lng: 2 }], picked: null },
				],
			},
			components: [
				{
					id: "root",
					component: "List",
					children: { path: "/trips", componentId: "map" },
				},
				{
					id: "map",
					component: "Map",
					data: { "@path": "places" },
					value: { "@path": "picked" },
					action: {
						event: { name: "pick", context: { at: { "@path": "picked" } } },
					},
				},
			],
			handlers: {
				pick: "def handle(state, event):\n    return {**state, 'last': event['at']}\n",
			},
		};

		const { played } = await playFixed(app, [
			{ pick: "/trips/1/picked", index: 0 },
		]);

		expect(played.failure).toBeUndefined();
		const at = { lat: 1, lng: 2, index: 0 };
		expect((played.state.trips as { picked: unknown }[])[1].picked).toEqual(at);
		expect(played.state.last).toEqual(at);
	});
});

describe("play", () => {
	test("starts from the state the start hook gives", async () => {
		const { app } = shared("log");

		const { played } = await playFixed(app, [
			{ fill: "/entry", value: "second" },
		]);

		expect(played.start).toEqual({ entry: "", log: "first\n" });
		expect(played.state).toEqual({ entry: "second", log: "first\n" });
	});

	test("fails before any step when the start hook fails", async () => {
		const app: App = {
			...COUNTER,
			hooks: { start: "def handle(state, event):\n    return 1 / 0\n" },
		};

		const played = await play(pool, app, [{ press: "increment" }]);

		expect(played.failure).toMatchObject({ handler: "hooks.start" });
		expect(played).toMatchObject({
			start: { count: 0 },
			state: { count: 0 },
			states: [],
		});
	});

	test("does not reach a press without a button", async () => {
		const played = await play(pool, COUNTER, [{ press: "reset" }]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "no component sends 'reset'",
		});
		expect(played.state).toEqual({ count: 0 });
	});

	test("does not reach a press past the last sender", async () => {
		const app: App = {
			data: { draft: "", items: [] },
			components: [
				{
					id: "root",
					component: "Column",
					children: ["draft", "add", "items", "remove"],
				},
				...TODO.components.filter((c) => c.id !== "root"),
				{ id: "remove_label", component: "Text", text: "Remove" },
				{
					id: "remove",
					component: "Button",
					child: "remove_label",
					action: { event: { name: "remove" } },
				},
			],
			handlers: { ...TODO.handlers, remove: HANDLE },
		};

		const played = await play(pool, app, [{ press: "remove", item: 1 }]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "'remove' is sent by 1 component, not 2",
		});
	});

	test("says how many senders there are", async () => {
		const app: App = {
			data: { n: 0 },
			components: [
				{ id: "root", component: "Column", children: ["a", "b"] },
				{ id: "label", component: "Text", text: "Go" },
				{
					id: "a",
					component: "Button",
					child: "label",
					action: { event: { name: "go" } },
				},
				{
					id: "b",
					component: "Button",
					child: "label",
					action: { event: { name: "go" } },
				},
			],
			handlers: { go: HANDLE },
		};

		const played = await play(pool, app, [{ press: "go", item: 2 }]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "'go' is sent by 2 components, not 3",
		});
	});

	test("sends the context of the pressed list item", async () => {
		const app: App = {
			data: { draft: "", items: [{ text: "milk" }, { text: "eggs" }] },
			components: [
				...TODO.components.filter(
					(c) => c.id !== "item" && c.id !== "item_done",
				),
				{ id: "item", component: "Row", children: ["item_text", "pick"] },
				{ id: "pick_label", component: "Text", text: "Pick" },
				{
					id: "pick",
					component: "Button",
					child: "pick_label",
					action: {
						event: { name: "pick", context: { text: { "@path": "text" } } },
					},
				},
			],
			handlers: {
				add: TODO.handlers.add,
				pick: "def handle(state, event):\n    return {**state, 'draft': event['text']}\n",
			},
		};

		const played = await play(pool, app, [{ press: "pick", item: 1 }]);

		expect(played.failure).toBeUndefined();
		expect(played.state.draft).toBe("eggs");
	});

	test("does not reach a fill without an input", async () => {
		const played = await play(pool, COUNTER, [{ fill: "/count", value: 5 }]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "no input is bound to '/count'",
		});
		expect(played.state).toEqual({ count: 0 });
	});

	test("does not reach a fill on an input with a fixed value", async () => {
		const app: App = {
			data: { name: "" },
			components: [
				{ id: "root", component: "TextField", label: "Name", value: "fixed" },
			],
			handlers: {},
		};

		const played = await play(pool, app, [{ fill: "/name", value: "Ada" }]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "no input is bound to '/name'",
		});
	});

	test("stops at the first failing handler", async () => {
		const app: App = {
			...COUNTER,
			handlers: {
				...COUNTER.handlers,
				decrement: "def handle(state, event):\n    return 1 / 0\n",
			},
		};

		const played = await play(pool, app, [
			{ press: "decrement" },
			{ press: "increment" },
		]);

		expect(played.failure).toMatchObject({
			kind: "raised",
			handler: "decrement",
		});
		expect(played.state).toEqual({ count: 0 });
	});

	test("reaches a press inside tabs", async () => {
		const app: App = {
			data: { count: 0 },
			components: [
				{
					id: "root",
					component: "Tabs",
					tabs: [{ title: "Main", child: "go" }],
				},
				...button({ event: { name: "go" } }),
			],
			handlers: { go: "def handle(state, event):\n    return {'count': 1}\n" },
		};

		const played = await play(pool, app, [{ press: "go" }]);

		expect(played.failure).toBeUndefined();
		expect(played.state).toEqual({ count: 1 });
	});

	test("runs no handler for a press the renderer rejects", async () => {
		const app: App = {
			data: { n: 1 },
			components: [
				{ id: "root", component: "Column", children: ["go"] },
				...button({ event: { name: "go", userMessage: { "@path": "/n" } } }),
			],
			handlers: { go: "def handle(state, event):\n    return {'n': 2}\n" },
		};

		const played = await play(pool, app, [{ press: "go" }]);

		expect(played.failure).toMatchObject({ kind: "unreachable" });
		expect((played.failure as { message: string }).message).toContain(
			"rejected",
		);
		expect(played.state).toEqual({ n: 1 });
	});

	test("rejects a new state the renderer refuses", async () => {
		const app: App = {
			data: { a: { b: "" } },
			components: [
				{ id: "root", component: "Column", children: ["field", "go"] },
				{
					id: "field",
					component: "TextField",
					label: "B",
					value: { "@path": "/a/b" },
				},
				...button({ event: { name: "go" } }),
			],
			handlers: { go: "def handle(state, event):\n    return {'a': 1}\n" },
		};

		const played = await play(pool, app, [
			{ press: "go" },
			{ fill: "/a/b", value: "x" },
		]);

		expect(played.failure).toMatchObject({ kind: "rejected" });
		const step = (played.failure as { step: number }).step;
		expect([0, 1]).toContain(step);
		expect(played.states).toHaveLength(step);
	});

	test("lets an error outside the sandbox through", async () => {
		const broken = {
			checkout: () => Promise.reject(new Error("no worker")),
		} as unknown as Monty;

		await expect(
			play(broken, COUNTER, [{ press: "increment" }]),
		).rejects.toThrow("no worker");
	});

	test("takes a state with a key named kind as a new state", async () => {
		const app: App = {
			...COUNTER,
			handlers: {
				...COUNTER.handlers,
				increment:
					"def handle(state, event):\n    return {'kind': 'note', 'count': 1}\n",
			},
		};

		const played = await play(pool, app, [{ press: "increment" }]);

		expect(played.failure).toBeUndefined();
		expect(played.state).toEqual({ kind: "note", count: 1 });
	});

	test("leaves the app's initial data alone", async () => {
		const app: App = {
			data: { name: "" },
			components: [
				{
					id: "root",
					component: "TextField",
					label: "Name",
					value: { "@path": "/name" },
				},
			],
			handlers: {},
		};

		await play(pool, app, [{ fill: "/name", value: "Ada" }]);

		expect(app.data).toEqual({ name: "" });
	});

	test.each([
		[-1, undefined],
		[-2, "'go' is sent by 1 component, not 2 from the end"],
	])(
		"counts a press with item %i from the last sender",
		async (item, error) => {
			const app: App = {
				data: { count: 0 },
				components: [
					{ id: "root", component: "Column", children: ["go"] },
					...button({ event: { name: "go" } }),
				],
				handlers: {
					go: "def handle(state, event):\n    return {'count': 1}\n",
				},
			};

			const played = await play(pool, app, [{ press: "go", item }]);

			expect(played.failure?.message).toBe(error);
		},
	);

	test("records the state after each step", async () => {
		const played = await play(pool, COUNTER, [
			{ press: "increment" },
			{ press: "increment" },
		]);

		expect(played.states).toEqual([{ count: 1 }, { count: 2 }]);
	});

	test("keeps each recorded state apart", async () => {
		const app: App = {
			data: { name: "" },
			components: [
				{
					id: "root",
					component: "TextField",
					label: "Name",
					value: { "@path": "/name" },
				},
			],
			handlers: {},
		};

		const played = await play(pool, app, [
			{ fill: "/name", value: "Ada" },
			{ fill: "/name", value: "Grace" },
		]);

		expect(played.states).toEqual([{ name: "Ada" }, { name: "Grace" }]);
	});

	test("refuses a press on a button its checks disable", async () => {
		const played = await play(pool, SIGNUP, [{ press: "register" }]);

		expect(played.failure).toMatchObject({ kind: "unreachable", step: 0 });
		const { message } = played.failure as { message: string };
		expect(message).toMatch(/^'register' is disabled:/);
		expect(message).toContain("A name is required");
		expect(played.state.registered).toBeNull();
	});

	test("fails when a button expected to be disabled is enabled", async () => {
		const played = await play(pool, COUNTER, [
			{ press: "increment", disabled: true },
		]);

		expect(played.failure).toEqual({
			kind: "unreachable",
			step: 0,
			message: "'increment' is enabled",
		});
		expect(played.state).toEqual({ count: 0 });
	});

	test.each([
		["content", true],
		["trigger", false],
		["outside", false],
	])(
		"needs a Modal's content for a press within it, the button in its %s",
		async (where, reached) => {
			const played = await play(pool, modalApp(where), [
				{ press: "clear", within: "Modal" },
			]);

			if (reached) {
				expect(played.failure).toBeUndefined();
				expect(played.state).toEqual({ items: [] });
			} else {
				expect(played.failure).toEqual({
					kind: "unreachable",
					step: 0,
					message: "no component within a Modal sends 'clear'",
				});
			}
		},
	);

	test("reaches a press within a card", async () => {
		const app: App = {
			data: { n: 0 },
			components: [
				{ id: "root", component: "Card", child: "go" },
				...button({ event: { name: "go" } }),
			],
			handlers: { go: "def handle(state, event):\n    return {'n': 1}\n" },
		};

		const played = await play(pool, app, [{ press: "go", within: "Card" }]);

		expect(played.failure).toBeUndefined();
		expect(played.state).toEqual({ n: 1 });
	});
});

function modalApp(where: string): App {
	const text = (id: string, t: string) => ({ id, component: "Text", text: t });
	const clear = {
		id: "clear",
		component: "Button",
		child: "clear_label",
		action: { event: { name: "clear" } },
	};
	const open = {
		id: "open",
		component: "Button",
		child: "open_label",
		action: { event: { name: "noop" } },
	};
	const body = { id: "body", component: "Column", children: ["sure"] };
	const modal = {
		id: "modal",
		component: "Modal",
		trigger: "open",
		content: "body",
	};
	const root = { id: "root", component: "Column", children: ["modal"] };
	let components: Component[] = [
		root,
		modal,
		text("open_label", "Clear all"),
		body,
		text("sure", "Sure?"),
		text("clear_label", "Yes"),
	];
	if (where === "content") {
		body.children.push("clear");
		components.push(clear, open);
	} else if (where === "trigger") {
		modal.trigger = "clear";
		components = [...components.filter((c) => c.id !== "open_label"), clear];
	} else {
		root.children.push("clear");
		components.push(clear, open);
	}
	return {
		data: { items: [1] },
		components,
		handlers: {
			clear: "def handle(state, event):\n    return {'items': []}\n",
			noop: HANDLE,
		},
	};
}

describe("failureText", () => {
	test("names a failing handler", () => {
		expect(
			failureText(new HandlerFailed("go", "raised", "ZeroDivisionError")),
		).toBe("handler 'go': ZeroDivisionError");
	});

	test("is the message of a step the app refused", () => {
		expect(failureText({ kind: "unreachable", step: 0, message: "no" })).toBe(
			"no",
		);
	});
});
