// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { Monty } from "@pydantic/monty/wasm";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import {
	afterAll,
	afterEach,
	beforeAll,
	describe,
	expect,
	test,
	vi,
} from "vitest";
import { parse } from "yaml";
import type { App, State } from "@/lib/app";
import { clickedAt } from "./map";
import { Preview } from "./Preview";

const PLACES: App = parse(
	readFileSync(`${__dirname}/../../tests/apps/places.yaml`, "utf8"),
).app;

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 1 });
	// jsdom lays nothing out, and Leaflet fits its view to the container's size.
	vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(600);
	vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(320);
});

afterAll(async () => {
	vi.restoreAllMocks();
	await pool.close();
});

afterEach(cleanup);

function show(app: App) {
	const presses: [string, State][] = [];
	const changes: State[] = [];
	render(
		<Preview
			app={app}
			pool={pool}
			onPress={(action, context) => presses.push([action, context])}
			onChange={(data) => changes.push(data)}
		/>,
	);
	return { presses, changes };
}

const placed = (places: unknown[]): App => ({
	...PLACES,
	data: { ...PLACES.data, places },
});

const shown = (app: App): App => ({
	...app,
	components: [
		{ id: "root", component: "Column", children: ["map"] },
		{ id: "map", component: "Map", data: { "@path": "/places" } },
	],
	handlers: {},
});

const STREET_ZOOM = 13;

const markers = () =>
	[...document.querySelectorAll("path.leaflet-interactive")] as Element[];

/** The zoom level of the tiles on screen. */
function zoom(): number {
	const tile = document.querySelector("img.leaflet-tile") as HTMLImageElement;
	return Number(tile.src.split("/").at(-3));
}

describe("Map", () => {
	test("draws a marker for each place with coordinates in range", async () => {
		show(PLACES);

		await waitFor(() => expect(markers()).toHaveLength(2));
	});

	test("loads OpenStreetMap's tiles and credits them", async () => {
		show(PLACES);

		await waitFor(() => expect(markers()).toHaveLength(2));
		const tile = document.querySelector("img.leaflet-tile") as HTMLImageElement;
		expect(tile.src).toMatch(/^https:\/\/tile\.openstreetmap\.org\//);
		expect(screen.getByText("OpenStreetMap")).toBeTruthy();
	});

	test("takes the full width in a stacking context of its own", async () => {
		show(PLACES);

		await waitFor(() => expect(markers()).toHaveLength(2));
		const map = document.querySelector(".leaflet-container") as HTMLElement;
		expect(map.parentElement?.style.isolation).toBe("isolate");
		expect(map.parentElement?.style.width).toBe("100%");
		expect(map.parentElement?.style.minWidth).toBe("280px");
	});

	test("shows a marker's label when it is clicked", async () => {
		show(shown(PLACES));
		await waitFor(() => expect(markers()).toHaveLength(2));

		fireEvent.click(markers()[0]);

		expect(await screen.findByText("Acropolis")).toBeTruthy();
	});

	test("writes a marker's place and index and sends the action once", async () => {
		const { presses, changes } = show(PLACES);
		await waitFor(() => expect(markers()).toHaveLength(2));

		fireEvent.click(markers()[1]);

		const at = { lat: 38.25, lng: 21.73, index: 2 };
		await waitFor(() => expect(changes.at(-1)?.count).toBe(2));
		expect(presses).toEqual([["pick", { at }]]);
		expect(changes.at(-1)?.picked).toEqual(at);
	});

	test("writes a click on the map rounded and sends the action once", async () => {
		const { presses, changes } = show(PLACES);
		await waitFor(() => expect(markers()).toHaveLength(2));

		const map = document.querySelector(".leaflet-container") as HTMLElement;
		fireEvent.click(map, { clientX: 437, clientY: 101 });

		await waitFor(() => expect(changes.at(-1)?.count).toBe(4));
		expect(presses).toHaveLength(1);
		const [action, { at }] = presses[0] as [string, { at: State }];
		expect(action).toBe("pick");
		expect(Object.keys(at)).toEqual(["lat", "lng"]);
		for (const value of Object.values(at) as number[]) {
			expect(Number(value.toFixed(6))).toBe(value);
		}
		expect(changes.at(-1)?.picked).toEqual(at);
	});

	test("sends nothing from a map without an action", async () => {
		const { presses, changes } = show(shown(PLACES));
		await waitFor(() => expect(markers()).toHaveLength(2));

		fireEvent.click(document.querySelector(".leaflet-container") as Element);
		fireEvent.click(markers()[0]);

		expect(await screen.findByText("Acropolis")).toBeTruthy();
		expect(presses).toEqual([]);
		expect(changes).toEqual([]);
	});

	test("shows the whole world without places", async () => {
		show(shown(placed([])));

		await waitFor(() => expect(zoom()).toBe(0));
		expect(markers()).toEqual([]);
	});

	test("shows the street around one place", async () => {
		show(shown(placed([{ lat: 37.97, lng: 23.72 }])));

		await waitFor(() => expect(markers()).toHaveLength(1));
		expect(zoom()).toBe(13);
	});

	test("fits several places", async () => {
		show(
			shown(
				placed([
					{ lat: 37.97, lng: 23.72 },
					{ lat: 40.64, lng: 22.94 },
				]),
			),
		);

		await waitFor(() => expect(markers()).toHaveLength(2));
		expect(zoom()).toBeGreaterThan(1);
		expect(zoom()).toBeLessThan(13);
	});

	test("fits the view again when a handler adds a place", async () => {
		const { changes } = show({
			...placed([{ lat: 37.97, lng: 23.72 }]),
			handlers: {
				pick: "def handle(state, event):\n    return {**state, 'places': state['places'] + [{'lat': -33.86, 'lng': 151.21}], 'count': 2}\n",
			},
		});
		await waitFor(() => expect(markers()).toHaveLength(1));
		expect(zoom()).toBe(13);

		const map = document.querySelector(".leaflet-container") as HTMLElement;
		fireEvent.click(map, { clientX: 0, clientY: 0 });

		await waitFor(() => expect(changes.at(-1)?.count).toBe(2));
		await waitFor(() => expect(markers()).toHaveLength(2));
		await waitFor(() => expect(zoom()).toBeLessThan(STREET_ZOOM));
	});
});

describe("clickedAt", () => {
	test("rounds a longitude in range as play() does", () => {
		expect(clickedAt({ lat: 37.9700005, lng: 23.7200005 })).toEqual({
			lat: 37.97,
			lng: 23.720001,
		});
	});

	test("brings a longitude from another copy of the world into range", () => {
		expect(clickedAt({ lat: 0, lng: 203.72 })).toEqual({
			lat: 0,
			lng: -156.28,
		});
		expect(clickedAt({ lat: 0, lng: -196.28 })).toEqual({
			lat: 0,
			lng: 163.72,
		});
	});
});
