// @vitest-environment jsdom

import { Monty } from "@pydantic/monty/wasm";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterAll, afterEach, beforeAll, describe, expect, test } from "vitest";
import type { App } from "@/lib/app";
import { chartValue } from "./chart";
import { Preview } from "./Preview";

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 1 });
});

afterAll(async () => {
	await pool.close();
});

afterEach(cleanup);

function charted(
	chart: Record<string, unknown>,
	points: unknown,
	handlers: Record<string, string> = {},
	extra: Record<string, unknown>[] = [],
): App {
	return {
		data: { points },
		components: [
			{
				id: "root",
				component: "Column",
				children: ["chart", ...extra.map((c) => c.id as string)],
			},
			{
				id: "chart",
				component: "Chart",
				data: { "@path": "/points" },
				...chart,
			},
			...extra,
		],
		handlers,
	};
}

function show(app: App) {
	render(<Preview app={app} pool={pool} />);
	return screen.getByTestId("surface");
}

const WEEK = [
	{ day: "mon", kg: 81, target: 80 },
	{ day: "tue", kg: 80.5, target: 80 },
	{ day: "wed", kg: 80, target: 79 },
];

describe("chartValue", () => {
	test.each([
		[3, 3],
		[-1.5, -1.5],
		["4.5", 4.5],
		[" 7 ", 7],
		["", null],
		[" ", null],
		["abc", null],
		["1e400", null],
		[Number.NaN, null],
		[Number.POSITIVE_INFINITY, null],
		[null, null],
		[true, null],
		[[1], null],
	])("takes %j as %j", (raw, value) => {
		expect(chartValue(raw)).toBe(value);
	});
});

describe("Chart", () => {
	test("draws a line per series, with a legend for more than one", async () => {
		const surface = show(
			charted({ kind: "line", x: "day", y: ["kg", "target"] }, WEEK),
		);

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-line-curve")).toHaveLength(2),
		);
		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-legend-item")).toHaveLength(2),
		);
	});

	test("shows no legend for one series", async () => {
		const surface = show(charted({ kind: "line", x: "day", y: ["kg"] }, WEEK));

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-line-curve")).toHaveLength(1),
		);
		expect(surface.querySelectorAll(".recharts-legend-item")).toHaveLength(0);
	});

	test("draws a bar per point of each series", async () => {
		const surface = show(
			charted({ kind: "bar", x: "day", y: ["kg", "target"] }, WEEK),
		);

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-bar-rectangle")).toHaveLength(
				6,
			),
		);
	});

	test("draws an area per series", async () => {
		const surface = show(charted({ kind: "area", x: "day", y: ["kg"] }, WEEK));

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-area-area")).toHaveLength(1),
		);
	});

	test("draws a symbol per point that has a value, numeric strings included", async () => {
		const points = [
			{ day: "mon", kg: 81 },
			{ day: "tue", kg: "80.5" },
			{ day: "wed", kg: "heavy" },
			{ day: "thu", kg: null },
		];
		const surface = show(
			charted({ kind: "scatter", x: "day", y: ["kg"] }, points),
		);

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-symbols")).toHaveLength(2),
		);
	});

	test("places a scatter's points by their x, whichever values are missing", async () => {
		const points = [
			{ day: "mon", kg: 81, target: 80 },
			{ day: "tue", kg: null, target: 80 },
			{ day: "wed", kg: 79, target: 79 },
		];
		const surface = show(
			charted({ kind: "scatter", x: "day", y: ["kg", "target"] }, points),
		);
		const xs = () =>
			[...surface.querySelectorAll(".recharts-scatter")].map((series) =>
				[...series.querySelectorAll(".recharts-symbols")].map((symbol) =>
					symbol.getAttribute("cx"),
				),
			);

		await waitFor(() => expect(xs()).toHaveLength(2));
		const [kg, target] = xs();
		expect(kg).toEqual([target[0], target[2]]);
		const [mon, tue, wed] = target.map(Number);
		expect(mon < tue && tue < wed).toBe(true);
	});

	test("leaves a gap in a line for a value that is missing", async () => {
		const points = [
			{ day: "mon", kg: 81 },
			{ day: "tue", kg: "n/a" },
			{ day: "wed", kg: "80" },
		];
		const surface = show(
			charted({ kind: "line", x: "day", y: ["kg"] }, points),
		);

		await waitFor(() =>
			expect(
				surface.querySelector(".recharts-line-curve")?.getAttribute("d"),
			).toMatch(/^M[^M]*M[^M]*$/),
		);
	});

	test("draws a pie slice per positive value, named by x in its legend", async () => {
		const totals = [
			{ category: "food", total: 120 },
			{ category: "rent", total: "800" },
			{ category: "fun", total: 0 },
			{ category: "gifts", total: -5 },
			{ category: "other", total: "lots" },
		];
		const surface = show(
			charted({ kind: "pie", x: "category", y: ["total"] }, totals),
		);

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-pie-sector")).toHaveLength(2),
		);
		// The legend renders a tick after the slices.
		await waitFor(() =>
			expect(
				[...surface.querySelectorAll(".recharts-legend-item")].map(
					(item) => item.textContent,
				),
			).toEqual(["food", "rent"]),
		);
		const fills = [
			...surface.querySelectorAll(".recharts-pie-sector path"),
		].map((path) => path.getAttribute("fill"));
		expect(new Set(fills).size).toBe(2);
	});

	test.each([[[]], ["nope"], [[1, 2]], [[{ day: "mon" }, 3]]])(
		"shows that there is no data for %j",
		async (points) => {
			show(charted({ kind: "line", x: "day", y: ["kg"] }, points));

			expect(await screen.findByText("No data yet.")).toBeTruthy();
		},
	);

	test("draws a point a handler appends", async () => {
		const app = charted(
			{ kind: "bar", x: "day", y: ["kg"] },
			[{ day: "mon", kg: 81 }],
			{
				add: "def handle(state, event):\n    return {**state, 'points': state['points'] + [{'day': 'tue', 'kg': 80}]}\n",
			},
			[
				{
					id: "add",
					component: "Button",
					child: "add_label",
					action: { event: { name: "add" } },
				},
				{ id: "add_label", component: "Text", text: "Add" },
			],
		);
		const surface = show(app);
		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-bar-rectangle")).toHaveLength(
				1,
			),
		);

		fireEvent.click(screen.getByRole("button", { name: "Add" }));

		await waitFor(() =>
			expect(surface.querySelectorAll(".recharts-bar-rectangle")).toHaveLength(
				2,
			),
		);
	});
});
