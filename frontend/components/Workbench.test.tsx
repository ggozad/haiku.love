// @vitest-environment jsdom

import { pathToFileURL } from "node:url";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import type { App } from "@/lib/app";
import { type Listed, listApps } from "@/lib/apps";
import { Workbench } from "./Workbench";

// Tests run from frontend/.
const APPS: Listed[] = listApps(pathToFileURL(`${process.cwd()}/../`));

const SLOW: App = {
	data: { n: 0 },
	components: [
		{ id: "root", component: "Column", children: ["go"] },
		{
			id: "go",
			component: "Button",
			child: "go_label",
			action: { event: { name: "go" } },
		},
		{ id: "go_label", component: "Text", text: "Slow" },
	],
	handlers: {
		go: "import time\ndef handle(state, event):\n    time.sleep(0.4)\n    return {'n': 1}\n",
	},
};

// Validation loads each handler, so a handler that sleeps when loaded validates slowly.
const SLOW_TO_OPEN: App = {
	...SLOW,
	handlers: { go: `import time\ntime.sleep(0.4)\n${SLOW.handlers.go}` },
};

afterEach(cleanup);

function state() {
	return JSON.parse(screen.getByTestId("state").textContent ?? "");
}

function open(group: string, name: string) {
	const list = screen.getByRole("list", { name: group });
	fireEvent.click(within(list).getByRole("button", { name }));
}

function paste(text: string) {
	fireEvent.change(screen.getByRole("textbox", { name: "App JSON" }), {
		target: { value: text },
	});
	fireEvent.click(screen.getByRole("button", { name: "Open" }));
}

async function ready() {
	await waitFor(() =>
		expect(screen.queryByText("Starting the sandbox…")).toBeNull(),
	);
}

describe("Workbench", () => {
	test("opens a listed app and runs its handlers", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		open("Eval reference apps", "counter");
		fireEvent.click(await screen.findByRole("button", { name: "+" }));

		await waitFor(() => expect(state()).toEqual({ count: 1 }));
	});

	test("runs a listed app's host calls on its fixture", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		open("Test apps", "weather");
		fireEvent.input(await screen.findByRole("textbox", { name: "" }), {
			target: { value: "Athens" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Check" }));

		await waitFor(() =>
			expect(state()).toEqual({ city: "Athens", report: "Sunny, 24°C" }),
		);
	});

	test("opens a pasted app", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		paste(JSON.stringify(SLOW));

		await screen.findByRole("button", { name: "Slow" });
	});

	test("reports pasted text that is not JSON", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		paste("{data:");

		await screen.findByText(/^The text is not JSON/);
	});

	test("reports why a pasted app cannot run", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		paste(JSON.stringify({ ...SLOW, handlers: {} }));

		await screen.findByText("action 'go' has no handler");
		expect(screen.queryByTestId("surface")).toBeNull();
	});

	test("drops a result that arrives after switching apps", async () => {
		render(<Workbench apps={APPS} />);
		await ready();
		paste(JSON.stringify(SLOW));
		fireEvent.click(await screen.findByRole("button", { name: "Slow" }));
		await waitFor(() =>
			expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(true),
		);

		open("Eval reference apps", "counter");
		await screen.findByRole("button", { name: "+" });
		await new Promise((resolve) => setTimeout(resolve, 800));

		expect(state()).toEqual({ count: 0 });
		expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(false);
	});

	test("keeps the app opened last when an earlier one validates slower", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		paste(JSON.stringify(SLOW_TO_OPEN));
		open("Eval reference apps", "counter");
		await screen.findByRole("button", { name: "+" });
		await new Promise((resolve) => setTimeout(resolve, 800));

		expect(screen.queryByRole("button", { name: "Slow" })).toBeNull();
		expect(screen.queryByText(/host functions/)).toBeNull();
		expect(state()).toEqual({ count: 0 });
	});

	test("drops an app still validating when the page is left", async () => {
		const { unmount } = render(<Workbench apps={APPS} />);
		await ready();

		paste(JSON.stringify(SLOW_TO_OPEN));
		unmount();
		await new Promise((resolve) => setTimeout(resolve, 800));

		expect(document.body.textContent).toBe("");
	});

	test("opens nothing when an invalid paste follows a slow one", async () => {
		render(<Workbench apps={APPS} />);
		await ready();

		paste(JSON.stringify(SLOW_TO_OPEN));
		paste("{data:");
		await new Promise((resolve) => setTimeout(resolve, 800));

		expect(screen.getByText(/^The text is not JSON/)).toBeTruthy();
		expect(screen.queryByTestId("surface")).toBeNull();
	});
});
