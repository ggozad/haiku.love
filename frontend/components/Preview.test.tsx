// @vitest-environment jsdom
import { Monty } from "@pydantic/monty/wasm";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { StrictMode } from "react";
import { afterAll, afterEach, beforeAll, describe, expect, test } from "vitest";
import type { App } from "@/lib/app";
import { FixtureHost } from "@/lib/host";
import { type Driver, Preview } from "./Preview";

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
		render(<Preview app={INCREMENT} pool={pool} />);

		await press();

		await waitFor(() => expect(state().count).toBe(1));
	});

	test("shows what the user types in the state", async () => {
		render(<Preview app={INCREMENT} pool={pool} />);

		fireEvent.input(await screen.findByRole("textbox"), {
			target: { value: "Ada" },
		});

		await waitFor(() => expect(state().name).toBe("Ada"));
	});

	test("shows a handler's failure and keeps the state", async () => {
		const app = counter("def handle(state, event):\n    return 1 / 0\n");
		render(<Preview app={app} pool={pool} />);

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
				pool={pool}
				onPress={(action) => pressed.push(action)}
			/>,
		);

		await press();
		await screen.findByText(/ZeroDivisionError/);

		expect(pressed).toEqual(["go"]);
	});

	test("makes the surface inert while a handler runs", async () => {
		render(<Preview app={SLOW_INCREMENT} pool={pool} />);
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
		render(<Preview app={app} pool={pool} />);
		const surface = screen.getByTestId("surface");

		await press();

		await screen.findByText(/ZeroDivisionError/);
		expect(surface.hasAttribute("inert")).toBe(false);
	});

	test("puts back the initial data on reset and clears the failure", async () => {
		const app = counter("def handle(state, event):\n    return 1 / 0\n");
		render(<Preview app={app} pool={pool} />);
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
		render(<Preview app={INCREMENT} pool={pool} />);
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
		render(<Preview app={SLOW_INCREMENT} pool={pool} />);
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
		render(<Preview app={app} pool={pool} />);

		await waitFor(() =>
			expect(
				screen.getByTestId("surface").querySelector("strong")?.textContent,
			).toBe("bold"),
		);
	});

	test("folds the data and Reset away, and keeps them working", async () => {
		render(<Preview app={INCREMENT} pool={pool} folded />);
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
		render(<Preview app={app} pool={pool} folded />);

		await press();

		const failure = await screen.findByText(/ZeroDivisionError/);
		expect(failure.closest("details")).toBeNull();
	});

	test("runs host calls on the host it is given, as the app's grants allow", async () => {
		const app: App = {
			...counter(
				"def handle(state, event):\n    write_file('n.txt', 'one')\n    return {**state, 'count': len(read_file('n.txt'))}\n",
			),
			grants: { files: true },
		};
		const host = new FixtureHost({});
		render(<Preview app={app} pool={pool} host={host} />);

		fireEvent.click(await screen.findByRole("button", { name: "Go" }));

		await waitFor(() => expect(state()).toEqual({ count: 3, name: "" }));
		expect(host.files).toEqual({ "n.txt": "one" });
		await waitFor(() =>
			expect(screen.getByTestId("files").textContent).toBe("n.txt\none"),
		);
	});

	test("shows that an app granted files has none yet", async () => {
		render(
			<Preview app={{ ...INCREMENT, grants: { files: true } }} pool={pool} />,
		);

		expect((await screen.findByTestId("files")).textContent).toBe(
			"No files yet.",
		);
	});

	test("shows the app's starting files under the written ones", async () => {
		const app = {
			...INCREMENT,
			grants: { files: true },
			files: { "a.txt": "start", "b.txt": "start" },
		};
		const host = new FixtureHost({ files: { "b.txt": "written" } });
		render(<Preview app={app} pool={pool} host={host} />);

		await waitFor(() =>
			expect(screen.getByTestId("files").textContent).toBe(
				"a.txt\nstart\n\nb.txt\nwritten",
			),
		);
	});

	test("shows no files for an app not granted them", async () => {
		render(<Preview app={INCREMENT} pool={pool} />);

		await screen.findByRole("button", { name: "Go" });
		expect(screen.queryByTestId("files")).toBeNull();
	});

	test("refuses a host call the app is not granted", async () => {
		const app = counter(
			"def handle(state, event):\n    return {'x': fetch('https://a.example')}\n",
		);
		render(<Preview app={app} pool={pool} />);

		fireEvent.click(await screen.findByRole("button", { name: "Go" }));

		await screen.findByText(/NameError/);
	});
});

describe("Preview's start hook", () => {
	const hooked = (hook: string): App => ({
		...INCREMENT,
		grants: { files: true },
		files: { n: "0" },
		hooks: { start: hook },
	});
	const COUNTING = hooked(
		`${SLOW}def handle(state, event):\n    time.sleep(0.3)\n    n = int(read_file('n')) + 1\n    write_file('n', str(n))\n    return {**state, 'count': n}\n`,
	);

	test("starts from the state the hook gives, inert while it runs", async () => {
		const host = new FixtureHost({});
		render(<Preview app={COUNTING} pool={pool} host={host} />);

		await waitFor(() =>
			expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(true),
		);
		await waitFor(() => expect(state().count).toBe(1));
		expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(false);
	});

	test("runs no hook when it resumes from data it is given", async () => {
		const host = new FixtureHost({});
		render(
			<Preview
				app={COUNTING}
				pool={pool}
				host={host}
				start={{ count: 7, name: "" }}
			/>,
		);

		await new Promise((resolve) => setTimeout(resolve, 600));

		expect(state().count).toBe(7);
		expect(host.files).toEqual({});
	});

	test("shows a failing hook and keeps the initial data", async () => {
		render(
			<Preview
				app={hooked("def handle(state, event):\n    return 1 / 0\n")}
				pool={pool}
			/>,
		);

		await screen.findByText(/^hooks\.start: .*ZeroDivisionError/);
		expect(state()).toEqual({ count: 0, name: "" });
	});

	test("runs the hook again on reset, and stops the one running", async () => {
		const host = new FixtureHost({});
		render(<Preview app={COUNTING} pool={pool} host={host} />);
		await waitFor(() => expect(state().count).toBe(1));

		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		await new Promise((resolve) => setTimeout(resolve, 100));
		fireEvent.click(screen.getByRole("button", { name: "Reset" }));

		await waitFor(() => expect(state().count).toBe(2));
		await new Promise((resolve) => setTimeout(resolve, 600));
		expect(host.files).toEqual({ n: "2" });
	});

	test("stops the hook when the preview goes", async () => {
		const host = new FixtureHost({});
		const { unmount } = render(
			<Preview app={COUNTING} pool={pool} host={host} />,
		);
		await new Promise((resolve) => setTimeout(resolve, 100));

		unmount();
		await new Promise((resolve) => setTimeout(resolve, 600));

		expect(host.files).toEqual({});
	});

	test("runs the hook once under React's strict mode", async () => {
		const host = new FixtureHost({});
		render(
			<StrictMode>
				<Preview app={COUNTING} pool={pool} host={host} />
			</StrictMode>,
		);

		await waitFor(() => expect(state().count).toBe(1));
		await new Promise((resolve) => setTimeout(resolve, 600));
		expect(host.files).toEqual({ n: "1" });
		expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(false);
	});

	test("runs the hook once for resets in a row, and stays inert until it ends", async () => {
		const host = new FixtureHost({});
		render(<Preview app={COUNTING} pool={pool} host={host} />);
		const reset = screen.getByRole("button", { name: "Reset" });

		fireEvent.click(reset);
		fireEvent.click(reset);
		fireEvent.click(reset);

		await new Promise((resolve) => setTimeout(resolve, 150));
		expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(true);
		await waitFor(() => expect(state().count).toBe(1));
		await new Promise((resolve) => setTimeout(resolve, 600));
		expect(host.files).toEqual({ n: "1" });
	});

	test("runs no press queued before a reset", async () => {
		const host = new FixtureHost({});
		const app: App = {
			...counter(
				`${SLOW}def handle(state, event):\n    time.sleep(0.3)\n    write_file('pressed', 'yes')\n    return state\n`,
			),
			grants: { files: true },
		};
		render(<Preview app={app} pool={pool} host={host} />);
		await press();
		await press();

		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		await new Promise((resolve) => setTimeout(resolve, 900));

		expect(host.files).toEqual({});
	});

	test("runs handlers under React's strict mode", async () => {
		render(
			<StrictMode>
				<Preview app={INCREMENT} pool={pool} />
			</StrictMode>,
		);

		await press();

		await waitFor(() => expect(state().count).toBe(1));
	});
});

describe("Preview's driver", () => {
	async function driver(
		app: App,
		onPress?: (action: string) => void,
	): Promise<Driver> {
		let found: Driver | undefined;
		render(
			<Preview
				app={app}
				pool={pool}
				onDriver={(d) => {
					found = d;
				}}
				onPress={onPress}
			/>,
		);
		await waitFor(() => expect(found).toBeDefined());
		return found as Driver;
	}

	test("takes steps on the surface the user sees, and reports the data along the way", async () => {
		const pressed: string[] = [];
		const drive = await driver(INCREMENT, (action) => pressed.push(action));

		const played = await drive(
			[{ fill: "/name", value: "Ada" }, { press: "go" }],
			async () => true,
		);

		expect(played.start).toEqual({ count: 0, name: "" });
		expect(played.states).toEqual([
			{ count: 0, name: "Ada" },
			{ count: 1, name: "Ada" },
		]);
		await waitFor(() => expect(state()).toEqual({ count: 1, name: "Ada" }));
		expect(pressed).toEqual([]);
	});

	test("stops when told to before a step", async () => {
		const drive = await driver(INCREMENT);
		let asked = 0;

		const played = await drive(
			[{ press: "go" }, { press: "go" }],
			async () => ++asked === 1,
		);

		expect(played.states).toEqual([{ count: 1, name: "" }]);
		expect(played.failure).toBeUndefined();
	});

	test("takes no step once told to stop while it waits for the user's press", async () => {
		const drive = await driver(SLOW_INCREMENT);
		let go = true;
		await press();

		const played = drive([{ press: "go" }], async () => go);
		go = false;

		expect((await played).states).toEqual([]);
		await waitFor(() => expect(state().count).toBe(1));
	});

	test("shows a step's failing handler", async () => {
		const drive = await driver(
			counter("def handle(state, event):\n    return 1 / 0\n"),
		);

		const played = await drive([{ press: "go" }], async () => true);

		expect(played.failure).toMatchObject({ handler: "go" });
		expect(await screen.findByText(/^go: /)).toBeTruthy();
	});

	test("locks the surface and Reset while it drives", async () => {
		const drive = await driver(SLOW_INCREMENT);

		const played = drive([{ press: "go" }], async () => true);

		await waitFor(() =>
			expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(true),
		);
		expect(
			(screen.getByRole("button", { name: "Reset" }) as HTMLButtonElement)
				.disabled,
		).toBe(true);
		await played;
		await waitFor(() =>
			expect(screen.getByTestId("surface").hasAttribute("inert")).toBe(false),
		);
	});

	test("waits for the user's press in flight before it starts", async () => {
		const drive = await driver(SLOW_INCREMENT);
		await press();

		const played = await drive([{ press: "go" }], async () => true);

		expect(played.start.count).toBe(1);
		expect(played.states).toEqual([{ count: 2, name: "" }]);
	});

	test("is withdrawn when the preview goes", async () => {
		const seen: (Driver | undefined)[] = [];
		const { unmount } = render(
			<Preview app={INCREMENT} pool={pool} onDriver={(d) => seen.push(d)} />,
		);
		await waitFor(() => expect(seen).toHaveLength(1));

		unmount();

		expect(seen.at(-1)).toBeUndefined();
	});
});
