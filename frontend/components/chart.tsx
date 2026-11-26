"use client";

import { createComponentImplementation } from "@a2ui/react";
import type { ReactNode } from "react";
import {
	Area,
	AreaChart,
	Bar,
	BarChart,
	Cell,
	Legend,
	Line,
	LineChart,
	Pie,
	PieChart,
	Scatter,
	ScatterChart,
	Symbols,
	type SymbolsProps,
	Tooltip,
	XAxis,
	YAxis,
} from "recharts";
import { ChartApi } from "@/lib/app";

const COLOURS = [1, 2, 3, 4, 5].map((n) => `var(--chart-${n})`);
const SIZE = { width: "100%", height: 240 };

type Point = Record<string, unknown>;

/** A finite number, a string that parses as one as that number, anything else null. */
export function chartValue(raw: unknown): number | null {
	if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
	if (typeof raw !== "string" || raw.trim() === "") return null;
	const parsed = Number(raw);
	return Number.isFinite(parsed) ? parsed : null;
}

/** The points of `data` with each `y` value as chartValue() gives it, or undefined for anything but a non-empty list of objects. */
function pointsOf(data: unknown, y: string[]): Point[] | undefined {
	const isPoint = (item: unknown) =>
		typeof item === "object" && item !== null && !Array.isArray(item);
	if (!Array.isArray(data) || data.length === 0 || !data.every(isPoint)) {
		return undefined;
	}
	return data.map((point: Point) => ({
		...point,
		...Object.fromEntries(y.map((key) => [key, chartValue(point[key])])),
	}));
}

const colour = (index: number) => COLOURS[index % COLOURS.length];

function cartesian(
	kind: "line" | "bar" | "area" | "scatter",
	points: Point[],
	x: string,
	y: string[],
): ReactNode {
	const axes = [
		<XAxis key="x" dataKey={x} type="category" allowDuplicatedCategory />,
		<YAxis key="y" />,
		<Tooltip key="tooltip" />,
		...(y.length > 1 ? [<Legend key="legend" />] : []),
	];
	const series = y.map((key, index) => {
		const props = { dataKey: key, isAnimationActive: false };
		if (kind === "line") {
			return <Line key={key} {...props} stroke={colour(index)} />;
		}
		if (kind === "bar")
			return <Bar key={key} {...props} fill={colour(index)} />;
		if (kind === "area") {
			return (
				<Area
					key={key}
					{...props}
					stroke={colour(index)}
					fill={colour(index)}
				/>
			);
		}
		// A scatter draws a symbol for a missing value, so its shape draws nothing for one.
		const shape = (symbol: SymbolsProps & { payload?: Point }) =>
			symbol.payload?.[key] === null ? <g /> : <Symbols {...symbol} />;
		return <Scatter key={key} {...props} shape={shape} fill={colour(index)} />;
	});
	const Chart = {
		line: LineChart,
		bar: BarChart,
		area: AreaChart,
		scatter: ScatterChart,
	}[kind];
	return (
		<Chart responsive style={SIZE} data={points}>
			{axes}
			{series}
		</Chart>
	);
}

/** The Chart in the preview: its kind drawn from the list `data` is bound to. */
export const Chart = createComponentImplementation(ChartApi, ({ props }) => {
	const { kind, x, y } = props;
	const points = pointsOf(props.data, y);
	if (points === undefined) {
		return <p className="text-sm text-muted-foreground">No data yet.</p>;
	}
	if (kind !== "pie") return cartesian(kind, points, x, y);
	const [key] = y;
	const slices = points.filter(
		(point) => ((point[key] as number | null) ?? 0) > 0,
	);
	return (
		<PieChart responsive style={SIZE}>
			<Pie data={slices} dataKey={key} nameKey={x} isAnimationActive={false}>
				{slices.map((slice, index) => (
					<Cell key={String(slice[x])} fill={colour(index)} />
				))}
			</Pie>
			<Tooltip />
			<Legend />
		</PieChart>
	);
});
