import { readdirSync, readFileSync } from "node:fs";
import { Monty } from "@pydantic/monty/wasm";
import { afterAll, beforeAll, describe, expect, test } from "vitest";
import { parse } from "yaml";
import {
	type App,
	CATALOG_ID,
	clicked,
	coordinate,
	fileName,
	MAX_FILE_BYTES,
	markers,
	origin,
	validationErrors,
} from "./app";

const APPS = new URL("../../tests/apps/", import.meta.url);
const GRANTS: {
	origins: { valid: string[]; invalid: string[] };
	files: { valid: string[]; invalid: string[] };
	uploads: [string, string][];
	shapes: { grants: unknown[]; files: unknown[]; hooks: unknown[] };
} = parse(readFileSync(new URL("../grants.yaml", APPS), "utf8"));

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
		[
			{ data: {}, components: [], handlers: {}, grants: [] },
			"the app's grants are not an object",
		],
		[
			{ data: {}, components: [], handlers: {}, grants: { network: true } },
			"the app's grants have an unknown key 'network'",
		],
		[
			{ data: {}, components: [], handlers: {}, grants: { files: "yes" } },
			"the app's grants.files is not true or false",
		],
		[
			{ data: {}, components: [], handlers: {}, grants: { complete: 1 } },
			"the app's grants.complete is not true or false",
		],
		[
			{ data: {}, components: [], handlers: {}, grants: { fetch: [1] } },
			"the app's grants.fetch is not a list of strings",
		],
		[
			{ data: {}, components: [], handlers: {}, files: [] },
			"the app's files are not an object",
		],
		[
			{ data: {}, components: [], handlers: {}, files: { "a.txt": 1 } },
			"file 'a.txt' is not a string",
		],
	])("reports an app shaped like %j", async (app, error) => {
		expect(await validationErrors(pool, app)).toEqual([error]);
	});

	const granting = (grants: App["grants"], files?: App["files"]): App => ({
		data: {},
		components: BUTTON,
		handlers: { go: HANDLE },
		grants,
		...(files && { files }),
	});

	test.each(GRANTS.shapes.grants)(
		"refuses grants shaped like %j",
		async (grants) => {
			const errors = await validationErrors(pool, {
				data: {},
				components: [],
				handlers: {},
				grants,
			});

			expect(errors).toHaveLength(1);
			expect(errors[0]).toMatch(/^the app's grants/);
		},
	);

	test.each(GRANTS.shapes.files)(
		"refuses files shaped like %j",
		async (files) => {
			const errors = await validationErrors(pool, {
				data: {},
				components: [],
				handlers: {},
				files,
			});

			expect(errors).toHaveLength(1);
			expect(errors[0]).toMatch(/^(the app's files|file 'a.txt')/);
		},
	);

	test.each(GRANTS.shapes.hooks)(
		"refuses hooks shaped like %j",
		async (hooks) => {
			const errors = await validationErrors(pool, {
				data: {},
				components: [],
				handlers: {},
				hooks,
			});

			expect(errors).toHaveLength(1);
			expect(errors[0]).toMatch(/^the app's hooks/);
		},
	);

	test("reports a start hook that does not load", async () => {
		const errors = await validationErrors(pool, {
			data: {},
			components: BUTTON,
			handlers: { go: HANDLE },
			hooks: { start: "def handle(state)\n" },
		});

		expect(errors).toHaveLength(1);
		expect(errors[0]).toMatch(/^hook 'start': SyntaxError/);
	});

	test("takes a start hook that loads", async () => {
		expect(
			await validationErrors(pool, {
				data: {},
				components: BUTTON,
				handlers: { go: HANDLE },
				hooks: { start: HANDLE },
			}),
		).toEqual([]);
	});

	test.each(GRANTS.origins.valid)("grants the origin %s", async (url) => {
		expect(await validationErrors(pool, granting({ fetch: [url] }))).toEqual(
			[],
		);
	});

	test.each(GRANTS.origins.invalid)("refuses %j as an origin", async (url) => {
		expect(await validationErrors(pool, granting({ fetch: [url] }))).toEqual([
			`grants: '${url}' is not an origin, scheme://host[:port] with http or https and nothing after`,
		]);
	});

	test.each(GRANTS.files.valid)("takes the file name %j", async (name) => {
		expect(await validationErrors(pool, granting({}, { [name]: "x" }))).toEqual(
			[],
		);
	});

	test.each(GRANTS.files.invalid)("refuses the file name %j", async (name) => {
		expect(await validationErrors(pool, granting({}, { [name]: "x" }))).toEqual(
			[
				`file '${name}': a file name is letters, digits, '.', '_' and '-', starting with a letter or digit, at most 100 characters`,
			],
		);
	});

	test("refuses a starting file over the size limit, in UTF-8 bytes", async () => {
		const big = "é".repeat(MAX_FILE_BYTES / 2 + 1);

		expect(
			await validationErrors(pool, granting({}, { "big.txt": big })),
		).toEqual([`file 'big.txt' is over ${MAX_FILE_BYTES} bytes`]);
	});
});

describe("origin", () => {
	test("drops a URL's path and default port", () => {
		expect(origin("https://weather.example/Athens?x=1")).toBe(
			"https://weather.example",
		);
		expect(origin("https://weather.example:443/")).toBe(
			"https://weather.example",
		);
		expect(origin("http://weather.example:8080/a")).toBe(
			"http://weather.example:8080",
		);
		expect(origin("HTTP://Weather.Example/")).toBe("http://weather.example");
	});

	test.each([
		"ftp://a.example",
		"https://u:p@a.example",
		"https://a.example:x",
		"/a",
	])("finds no http origin in %s", (url) => {
		expect(origin(url)).toBeUndefined();
	});
});

describe("fileName", () => {
	test.each(GRANTS.uploads)(
		"stores an upload named %j as %j",
		(uploaded, stored) => {
			expect(fileName(uploaded)).toBe(stored);
		},
	);
});

describe("the file components", () => {
	const FILES = [
		{ id: "root", component: "Column", children: ["up", "down"] },
		{
			id: "up",
			component: "FileUpload",
			label: "Upload",
			value: { "@path": "/file" },
			action: { event: { name: "go" } },
		},
		{ id: "down", component: "FileDownload", label: "Save", file: "a.txt" },
	];
	const app = (grants: App["grants"]): App => ({
		data: { file: "" },
		components: FILES,
		handlers: { go: HANDLE },
		grants,
	});

	test("are in the app's catalog, under the id app.py gives it", async () => {
		expect(CATALOG_ID).toBe("https://haiku.love/catalogs/app/v1/catalog.json");
		expect(await validationErrors(pool, app({ files: true }))).toEqual([]);
	});

	test("send an upload's action to a handler", async () => {
		const local = {
			functionCall: { call: "formatString", args: { value: "x" } },
		};
		const errors = await validationErrors(pool, {
			...app({ files: true }),
			components: FILES.map((c) =>
				c.id === "up" ? { ...c, action: local } : c,
			),
			handlers: {},
		});

		expect(errors).toEqual([
			"component 'up': a FileUpload's action sends an event to a handler",
		]);
	});

	test("bind an upload's value to a path", async () => {
		const literal = FILES.map((c) =>
			c.id === "up" ? { ...c, value: "a.txt" } : c,
		);
		const errors = await validationErrors(pool, {
			...app({ files: true }),
			components: literal,
		});

		expect(errors).toEqual([
			"component 'up': a FileUpload's value binds the path its file's name is written to",
		]);
	});

	test("need the files grant", async () => {
		expect(await validationErrors(pool, app({}))).toEqual([
			"component 'up': a FileUpload needs the files grant",
			"component 'down': a FileDownload needs the files grant",
		]);
	});
});

describe("charts", () => {
	const CHARTS: {
		valid: Record<string, unknown>[];
		refused: { props: Record<string, unknown>; error: string }[];
		schema: Record<string, unknown>[];
	} = parse(readFileSync(new URL("../charts.yaml", APPS), "utf8"));

	const charted = (props: Record<string, unknown>): App => ({
		data: { points: [], totals: [] },
		components: [
			{ id: "root", component: "Column", children: ["chart"] },
			{ id: "chart", component: "Chart", ...props },
		],
		handlers: {},
	});

	test.each(CHARTS.valid)("takes the chart %j", async (props) => {
		expect(await validationErrors(pool, charted(props))).toEqual([]);
	});

	test.each(CHARTS.refused)(
		"refuses the chart $props with our error",
		async ({ props, error }) => {
			expect(await validationErrors(pool, charted(props))).toEqual([
				`component 'chart': ${error}`,
			]);
		},
	);

	test.each(CHARTS.schema)("refuses the chart %j", async (props) => {
		expect(await validationErrors(pool, charted(props))).not.toEqual([]);
	});
});

describe("maps", () => {
	const MAPS: {
		valid: Record<string, unknown>[];
		refused: { props: Record<string, unknown>; error: string }[];
		schema: Record<string, unknown>[];
		markers: {
			item: unknown;
			marker: [number, number, number, string | null] | null;
		}[];
		coordinates: [unknown, number | null][];
		rounding: [number, number][];
	} = parse(readFileSync(new URL("../maps.yaml", APPS), "utf8"));

	const mapped = (props: Record<string, unknown>): App => ({
		data: { places: [], picked: null },
		components: [
			{ id: "root", component: "Column", children: ["map"] },
			{ id: "map", component: "Map", ...props },
		],
		handlers: { pick: "def handle(state, event):\n    return state\n" },
	});

	test.each(MAPS.valid)("takes the map %j", async (props) => {
		expect(await validationErrors(pool, mapped(props))).toEqual([]);
	});

	test.each(MAPS.refused)(
		"refuses the map $props with our error",
		async ({ props, error }) => {
			expect(await validationErrors(pool, mapped(props))).toEqual([
				`component 'map': ${error}`,
			]);
		},
	);

	test.each(MAPS.schema)("refuses the map %j", async (props) => {
		expect(await validationErrors(pool, mapped(props))).not.toEqual([]);
	});

	test.each(MAPS.markers)("finds the marker of $item", ({ item, marker }) => {
		expect(markers([item])).toEqual(
			marker === null
				? []
				: [
						{
							index: marker[0],
							lat: marker[1],
							lng: marker[2],
							label: marker[3] ?? undefined,
						},
					],
		);
	});

	test("counts the items left out in a marker's index", () => {
		const places = [
			{ lat: 1, lng: 2 },
			{ lat: 100, lng: 0 },
			"x",
			{ lat: 3, lng: 4 },
		];

		expect(markers(places).map(({ index }) => index)).toEqual([0, 3]);
	});

	test("finds no markers in anything but a list", () => {
		expect(markers({ lat: 1, lng: 2 })).toEqual([]);
		expect(markers(null)).toEqual([]);
	});

	test.each(MAPS.coordinates)(
		"reads the coordinate %j as %j",
		(written, number) => {
			expect(coordinate(written)).toBe(number);
		},
	);

	test.each(MAPS.rounding)("writes a click at %j as %j", (value, written) => {
		const at = clicked(value, value);

		expect(at).toEqual({ lat: written, lng: written });
		expect(Object.is(at.lat, -0)).toBe(false);
	});
});
