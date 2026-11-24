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
import { Preview } from "./Preview";

const SLOW = "import time\n";

function counter(handler: string): App {
	return {
		data: { count: 0, name: "" },
		components: [
			{ id: "root", component: "Column", children: ["name", "go"] },
			{
				id: "name",
				component: "TextField",
				label: "Name",
				value: { "@path": "/name" },
			},
			{
				id: "go",
				component: "Button",
				child: "go_label",
				action: { event: { name: "go" } },
			},
			{ id: "go_label", component: "Text", text: "Go" },
		],
		handlers: { go: handler },
	};
}

const INCREMENT = counter(
	"def handle(state, event):\n    return {**state, 'count': state['count'] + 1}\n",
);
const SLOW_INCREMENT = counter(
	`${SLOW}def handle(state, event):\n    time.sleep(0.4)\n    return {**state, 'count': state['count'] + 1}\n`,
);

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 2 });
});

afterAll(async () => {
	await pool.close();
});

afterEach(cleanup);

function state() {
	return JSON.parse(screen.getByTestId("state").textContent ?? "");
}

async function press() {
	fireEvent.click(await screen.findByRole("button", { name: "Go" }));
}

describe("Preview", () => {
	test("runs a pressed button's handler and shows the new state", async () => {
		render(<Preview app={INCREMENT} grants={[]} pool={pool} />);

		await press();

		await waitFor(() => expect(state().count).toBe(1));
	});

	test("shows what the user types in the state", async () => {
		render(<Preview app={INCREMENT} grants={[]} pool={pool} />);

		fireEvent.input(await screen.findByRole("textbox"), {
			target: { value: "Ada" },
		});

		await waitFor(() => expect(state().name).toBe("Ada"));
	});

	test("shows a handler's failure and keeps the state", async () => {
		const app = counter("def handle(state, event):\n    return 1 / 0\n");
		render(<Preview app={app} grants={[]} pool={pool} />);

		await press();

		await screen.findByText(/ZeroDivisionError/);
		expect(state().count).toBe(0);
	});

	test("reports each press, whether its handler succeeds or fails", async () => {
		const pressed: string[] = [];
		const app = counter("def handle(state, event):\n    return 1 / 0\n");
		render(
			<Preview
				app={app}
				grants={[]}
				pool={pool}
				onPress={(action) => pressed.push(action)}
			/>,
		);

		await press();
		await screen.findByText(/ZeroDivisionError/);

		expect(pressed).toEqual(["go"]);
	});

	test("makes the surface inert while a handler runs", async () => {
		render(<Preview app={SLOW_INCREMENT} grants={[]} pool={pool} />);
		const surface = screen.getByTestId("surface");

		await press();

		await waitFor(() => expect(surface.hasAttribute("inert")).toBe(true));
		await waitFor(() => expect(state().count).toBe(1));
		expect(surface.hasAttribute("inert")).toBe(false);
	});

	test("makes the surface live again after a handler fails", async () => {
		const app = counter(
			`${SLOW}def handle(state, event):\n    time.sleep(0.4)\n    return 1 / 0\n`,
		);
		render(<Preview app={app} grants={[]} pool={pool} />);
		const surface = screen.getByTestId("surface");

		await press();

		await screen.findByText(/ZeroDivisionError/);
		expect(surface.hasAttribute("inert")).toBe(false);
	});

	test("puts back the initial data on reset and clears the failure", async () => {
		const app = counter("def handle(state, event):\n    return 1 / 0\n");
		render(<Preview app={app} grants={[]} pool={pool} />);
		fireEvent.input(await screen.findByRole("textbox"), {
			target: { value: "Ada" },
		});
		await press();
		await screen.findByText(/ZeroDivisionError/);

		fireEvent.click(screen.getByRole("button", { name: "Reset" }));

		await waitFor(() => expect(state()).toEqual({ count: 0, name: "" }));
		expect(screen.queryByText(/ZeroDivisionError/)).toBeNull();
	});

	test("puts back the initial data on every reset", async () => {
		render(<Preview app={INCREMENT} grants={[]} pool={pool} />);
		const reset = screen.getByRole("button", { name: "Reset" });
		fireEvent.click(reset);
		fireEvent.input(await screen.findByRole("textbox"), {
			target: { value: "Ada" },
		});
		await waitFor(() => expect(state().name).toBe("Ada"));

		fireEvent.click(reset);

		await waitFor(() => expect(state().name).toBe(""));
		expect(INCREMENT.data).toEqual({ count: 0, name: "" });
	});

	test("drops a result that arrives after a reset", async () => {
		render(<Preview app={SLOW_INCREMENT} grants={[]} pool={pool} />);
		const surface = screen.getByTestId("surface");
		await press();
		await waitFor(() => expect(surface.hasAttribute("inert")).toBe(true));

		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		expect(surface.hasAttribute("inert")).toBe(false);
		await new Promise((resolve) => setTimeout(resolve, 800));

		expect(state().count).toBe(0);
	});

	test("renders a text's Markdown", async () => {
		const app: App = {
			data: {},
			components: [{ id: "root", component: "Text", text: "**bold**" }],
			handlers: {},
		};
		render(<Preview app={app} grants={[]} pool={pool} />);

		await waitFor(() =>
			expect(
				screen.getByTestId("surface").querySelector("strong")?.textContent,
			).toBe("bold"),
		);
	});

	test("folds the data and Reset away, and keeps them working", async () => {
		render(<Preview app={INCREMENT} grants={[]} pool={pool} folded />);
		const data = screen.getByText("Data").closest("details") as HTMLElement;
		expect(data.hasAttribute("open")).toBe(false);
		expect(data.contains(screen.getByTestId("state"))).toBe(true);

		await press();
		await waitFor(() => expect(state().count).toBe(1));
		fireEvent.click(
			screen.getByRole("button", { name: "Reset", hidden: true }),
		);

		await waitFor(() => expect(state().count).toBe(0));
	});

	test("shows a handler's failure outside the folded data", async () => {
		const app = counter("def handle(state, event):\n    return 1 / 0\n");
		render(<Preview app={app} grants={[]} pool={pool} folded />);

		await press();

		const failure = await screen.findByText(/ZeroDivisionError/);
		expect(failure.closest("details")).toBeNull();
	});

	test("names the grants the preview lacks", () => {
		render(<Preview app={INCREMENT} grants={["fetch"]} pool={pool} />);

		expect(
			screen.getByText("The preview has no host functions: fetch."),
		).toBeTruthy();
	});

	test("says a pasted app has no host functions", () => {
		render(<Preview app={INCREMENT} grants={null} pool={pool} />);

		expect(screen.getByText("The preview has no host functions.")).toBeTruthy();
	});

	test("says nothing about host functions for an app without grants", () => {
		render(<Preview app={INCREMENT} grants={[]} pool={pool} />);

		expect(screen.queryByText(/host functions/)).toBeNull();
	});
});
