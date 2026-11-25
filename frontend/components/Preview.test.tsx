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
import { StrictMode } from "react";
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
import { type App, MAX_FILE_BYTES } from "@/lib/app";
import { FixtureHost, HostError } from "@/lib/host";
import { HOST_LIMITS } from "@/lib/runtime";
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

describe("Preview's files", () => {
	const UPLOAD: App = parse(
		readFileSync(`${__dirname}/../../tests/apps/upload.yaml`, "utf8"),
	).app;
	const fixture = () =>
		new FixtureHost({ completions: ["A short text.", "Still short."] });

	async function choose(content: BlobPart, name = "my notes.txt") {
		const input = await screen.findByLabelText("Upload a text");
		fireEvent.change(input, { target: { files: [new File([content], name)] } });
	}

	test("stores an upload under its plain name and runs its action", async () => {
		const host = fixture();
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		await choose("A long text.");

		await waitFor(() =>
			expect(state()).toEqual({
				file: "my_notes.txt",
				summary: "A short text.",
			}),
		);
		expect(host.files["my_notes.txt"]).toBe("A long text.");
		expect(host.prompts).toEqual(["Summarize: A long text."]);
	});

	test.each([
		[new Uint8Array([0xff, 0xfe]), "'my notes.txt' is not UTF-8 text"],
		[
			"x".repeat(MAX_FILE_BYTES + 1),
			`'my notes.txt' is over ${MAX_FILE_BYTES} bytes`,
		],
	])("refuses an upload that is not small UTF-8 text", async (content, why) => {
		const host = fixture();
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		await choose(content);

		await screen.findByText(`upload: ${why}`);
		expect(host.files).toEqual({});
		expect(host.prompts).toEqual([]);
		expect(state().file).toBe("");
	});

	test("does nothing when the user picks no file", async () => {
		const host = fixture();
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		fireEvent.change(await screen.findByLabelText("Upload a text"), {
			target: { files: [] },
		});
		await new Promise((resolve) => setTimeout(resolve, 100));

		expect(host.files).toEqual({});
		expect(state().file).toBe("");
	});

	test("takes an upload of exactly the size limit", async () => {
		const host = fixture();
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		await choose("x".repeat(MAX_FILE_BYTES));

		await waitFor(() => expect(state().summary).toBe("A short text."));
	});

	test("runs no action when the file cannot be stored", async () => {
		const host = fixture();
		host.write_file = () => Promise.reject(new HostError("OSError", "full"));
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		await choose("A long text.");

		await screen.findByText("upload: OSError: full");
		expect(host.prompts).toEqual([]);
	});

	test("drops an upload queued before a reset", async () => {
		const host = fixture();
		const app: App = {
			...UPLOAD,
			hooks: {
				start: `${SLOW}def handle(state, event):\n    time.sleep(0.3)\n    return state\n`,
			},
		};
		render(<Preview app={app} pool={pool} host={host} />);

		await choose("A long text.");
		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		await new Promise((resolve) => setTimeout(resolve, 900));

		expect(host.files).toEqual({});
		expect(host.prompts).toEqual([]);
	});

	const QUICK = {
		...HOST_LIMITS,
		calls: { ...HOST_LIMITS.calls, read_file: 0.1, write_file: 0.1 },
	};
	const never = () => new Promise<never>(() => {});
	const late = <T,>(value: T) =>
		new Promise<T>((resolve) => setTimeout(() => resolve(value), 300));

	test("gives up on a write past its limit, and runs no action", async () => {
		const host = fixture();
		host.write_file = never;
		render(<Preview app={UPLOAD} pool={pool} host={host} limits={QUICK} />);

		await choose("A long text.");

		await screen.findByText(
			"upload: TimeoutError: write_file took longer than 0.1 s",
		);
		expect(host.prompts).toEqual([]);
		expect(state().file).toBe("");
	});

	test("gives up on a read past its limit", async () => {
		const host = fixture();
		host.read_file = never;
		render(<Preview app={UPLOAD} pool={pool} host={host} limits={QUICK} />);

		fireEvent.click(
			await screen.findByRole("button", { name: "Save the summary" }),
		);

		await screen.findByText(
			"download: TimeoutError: read_file took longer than 0.1 s",
		);
	});

	test("runs no action for a write that ends after a reset", async () => {
		const host = fixture();
		const write = host.write_file.bind(host);
		host.write_file = (path, content) =>
			late(null).then(() => write(path, content));
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		await choose("A long text.");
		await new Promise((resolve) => setTimeout(resolve, 100));
		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		await new Promise((resolve) => setTimeout(resolve, 600));

		expect(host.prompts).toEqual([]);
		expect(state().file).toBe("");
		expect(screen.queryByText(/^upload:/)).toBeNull();
	});

	test("saves nothing for a read that ends after a reset", async () => {
		const saved = vi.fn(() => "blob:saved");
		vi.stubGlobal("URL", { ...URL, createObjectURL: saved });
		const host = fixture();
		host.read_file = () => late("text");
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		fireEvent.click(
			await screen.findByRole("button", { name: "Save the summary" }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		await new Promise((resolve) => setTimeout(resolve, 600));

		expect(saved).not.toHaveBeenCalled();
		expect(screen.queryByText(/^download:/)).toBeNull();
		vi.unstubAllGlobals();
	});

	test("runs no action for a write that ends after the preview goes", async () => {
		const host = fixture();
		host.write_file = () => late(null);
		const { unmount } = render(
			<Preview app={UPLOAD} pool={pool} host={host} />,
		);

		await choose("A long text.");
		await new Promise((resolve) => setTimeout(resolve, 100));
		unmount();
		await new Promise((resolve) => setTimeout(resolve, 600));

		expect(host.prompts).toEqual([]);
	});

	test("runs the upload's handler before a driver queued during its write", async () => {
		let found: Driver | undefined;
		const host = fixture();
		const write = host.write_file.bind(host);
		host.write_file = (path, content) =>
			late(null).then(() => write(path, content));
		render(
			<Preview
				app={UPLOAD}
				pool={pool}
				host={host}
				onDriver={(d) => {
					found = d;
				}}
			/>,
		);
		await waitFor(() => expect(found).toBeDefined());

		await choose("A long text.");
		await new Promise((resolve) => setTimeout(resolve, 100));
		const played = await (found as Driver)([], async () => true);

		expect(played.start).toEqual({
			file: "my_notes.txt",
			summary: "A short text.",
		});
		expect(host.prompts).toEqual(["Summarize: A long text."]);
	});

	test("drops the upload's handler when a reset comes while it runs", async () => {
		const app: App = {
			...UPLOAD,
			handlers: {
				summarize: `${SLOW}def handle(state, event):\n    time.sleep(0.3)\n    return {**state, 'summary': 'late'}\n`,
			},
		};
		render(<Preview app={app} pool={pool} host={fixture()} />);

		await choose("A long text.");
		await waitFor(() => expect(state().file).toBe("my_notes.txt"));
		fireEvent.click(screen.getByRole("button", { name: "Reset" }));
		await new Promise((resolve) => setTimeout(resolve, 600));

		expect(state()).toEqual({ file: "", summary: "" });
		expect(screen.queryByText(/stopped/)).toBeNull();
	});

	test("saves a download under its name", async () => {
		const saved: { name: string; text: Promise<string> }[] = [];
		vi.stubGlobal("URL", {
			...URL,
			createObjectURL: (blob: Blob) => {
				saved.push({ name: "", text: blob.text() });
				return "blob:saved";
			},
			revokeObjectURL: () => {},
		});
		const click = vi
			.spyOn(HTMLAnchorElement.prototype, "click")
			.mockImplementation(function (this: HTMLAnchorElement) {
				saved[saved.length - 1].name = this.download;
			});
		const host = fixture();
		host.files["summary.txt"] = "Saved text.";
		render(<Preview app={UPLOAD} pool={pool} host={host} />);

		fireEvent.click(
			await screen.findByRole("button", { name: "Save the summary" }),
		);

		await waitFor(() => expect(saved).toHaveLength(1));
		expect(saved[0].name).toBe("summary.txt");
		expect(await saved[0].text).toBe("Saved text.");
		click.mockRestore();
		vi.unstubAllGlobals();
	});

	test("shows why a download failed", async () => {
		render(<Preview app={UPLOAD} pool={pool} host={fixture()} />);

		fireEvent.click(
			await screen.findByRole("button", { name: "Save the summary" }),
		);

		await screen.findByText("download: FileNotFoundError: summary.txt");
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

	test("uploads on the surface the user sees", async () => {
		let found: Driver | undefined;
		const host = new FixtureHost({ completions: ["A short text."] });
		const app: App = parse(
			readFileSync(`${__dirname}/../../tests/apps/upload.yaml`, "utf8"),
		).app;
		render(
			<Preview
				app={app}
				pool={pool}
				host={host}
				onDriver={(d) => {
					found = d;
				}}
			/>,
		);
		await waitFor(() => expect(found).toBeDefined());

		const played = await (found as Driver)(
			[{ upload: "/file", name: "a.txt", content: "text" }],
			async () => true,
		);

		expect(played.failure).toBeUndefined();
		expect(played.state).toEqual({ file: "a.txt", summary: "A short text." });
		expect(host.files["a.txt"]).toBe("text");
	});

	test("fails an upload step whose write stalls", async () => {
		let found: Driver | undefined;
		const host = new FixtureHost({});
		host.write_file = () => new Promise<never>(() => {});
		const app: App = parse(
			readFileSync(`${__dirname}/../../tests/apps/upload.yaml`, "utf8"),
		).app;
		render(
			<Preview
				app={app}
				pool={pool}
				host={host}
				limits={{
					...HOST_LIMITS,
					calls: { ...HOST_LIMITS.calls, write_file: 0.1 },
				}}
				onDriver={(d) => {
					found = d;
				}}
			/>,
		);
		await waitFor(() => expect(found).toBeDefined());

		const played = await (found as Driver)(
			[{ upload: "/file", name: "a.txt", content: "text" }],
			async () => true,
		);

		expect(played.failure).toMatchObject({
			handler: "upload",
			message: "TimeoutError: write_file took longer than 0.1 s",
		});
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
