// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, test } from "vitest";
import { parse } from "yaml";
import type { App } from "@/lib/app";
import { built, FakeBackend, said } from "@/test/backend";
import { ChatPage } from "./ChatPage";

/** An eval case's reference app. Tests run from frontend/. */
function reference(name: string): App {
	return parse(
		readFileSync(`${process.cwd()}/../evals/reference/${name}.yaml`, "utf8"),
	);
}

const COUNTER = reference("counter");
const GREETING = reference("greeting");
const WAIT = { ms: 20, attempts: 5 };

let backend: FakeBackend;

beforeEach(async () => {
	sessionStorage.clear();
	localStorage.clear();
	backend = new FakeBackend();
	await backend.start();
});

afterEach(async () => {
	cleanup();
	await backend.stop();
});

function gate(): { promise: Promise<void>; open: () => void } {
	let open = () => {};
	const promise = new Promise<void>((resolve) => {
		open = resolve;
	});
	return { promise, open };
}

function page(pause = 0) {
	return render(<ChatPage base={backend.url} wait={WAIT} pause={pause} />);
}

function steps(
	app_id: string,
	press: string[],
	seconds = 30,
): { type: string; name: string; value: object } {
	return {
		type: "CUSTOM",
		name: "app_steps",
		value: {
			command: "c1",
			app_id,
			steps: press.map((name) => ({ press: name })),
			deadline: Date.now() / 1000 + seconds,
		},
	};
}

async function ready() {
	await screen.findByRole("textbox", { name: "Message" });
	// Starting Monty's pool takes over a second on a cold CI runner.
	await waitFor(
		() => expect(screen.queryByText("Starting the sandbox…")).toBeNull(),
		{ timeout: 10_000 },
	);
}

function box(): HTMLTextAreaElement {
	return screen.getByRole("textbox", { name: "Message" });
}

function type(text: string) {
	fireEvent.change(box(), { target: { value: text } });
}

function send(text: string) {
	type(text);
	fireEvent.keyDown(box(), { key: "Enter" });
}

function loadDraftKey(id: string) {
	return sessionStorage.getItem(`haiku.love.draft.${id}`);
}

/** The count the counter app shows. */
function count() {
	return Number(
		within(screen.getByTestId("surface")).getByText(/^-?\d+$/).textContent,
	);
}

function buildRun(app: unknown, reply: string, extra: object = {}, id = "b1") {
	const build = built(id, "A counter.", app);
	const answer = said("m1", reply);
	return {
		before: [...build.events, ...answer.events],
		commit: {
			messages: [...build.messages, answer.message],
			state: { app, app_id: id },
		},
		...extra,
	};
}

describe("ChatPage", () => {
	test("renders a reply as Markdown and keeps the turn", async () => {
		const session = backend.add();
		const answer = said("m1", "A **counter**, then.");
		backend.runs.push({
			before: answer.events,
			commit: { messages: [answer.message], state: {} },
		});
		page();
		await ready();

		send("A counter.");

		expect((await screen.findByText("counter")).tagName).toBe("STRONG");
		expect(screen.getByText("A counter.")).toBeTruthy();
		await waitFor(() => expect(session.runs).toHaveLength(1));
		expect(backend.bodies[0].threadId).toBe(session.id);
	});

	test("opens a built app while the reply is still running", async () => {
		backend.add();
		const held = gate();
		const build = built("b1", "A counter.", COUNTER);
		backend.runs.push({
			before: build.events,
			gate: held.promise,
			commit: { messages: build.messages, state: { app: COUNTER } },
		});
		page();
		await ready();

		send("A counter.");

		await screen.findByRole("button", { name: "+" });
		expect(screen.getByLabelText("Stop")).toBeTruthy();
		expect(screen.getByText("Changed the app")).toBeTruthy();
		held.open();
		await screen.findByLabelText("Send");
	});

	test("keeps the count of an app pressed before its committed snapshot", async () => {
		backend.add();
		const held = gate();
		backend.runs.push(buildRun(COUNTER, "Here it is.", { gate: held.promise }));
		page();
		await ready();
		send("A counter.");
		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await waitFor(() => expect(count()).toBe(1));

		held.open();
		await screen.findByLabelText("Send");

		expect(count()).toBe(1);
	});

	test("opens an edited app with its own initial data", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		const edited = { ...COUNTER, data: { count: 5 } };
		backend.runs.push(buildRun(edited, "It starts at 5.", {}, "b2"));
		page();
		await ready();
		send("A counter.");
		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await waitFor(() => expect(count()).toBe(1));
		await screen.findByLabelText("Send");

		send("Start at 5.");

		await waitFor(() => expect(count()).toBe(5));
	});

	test("gives a stopped message back when the run was not stored", async () => {
		const session = backend.add();
		backend.runs.push({
			before: said("m1", "Thinking").events,
			gate: gate().promise,
		});
		page();
		await ready();
		send("A counter.");
		await screen.findByText("Thinking");

		fireEvent.click(screen.getByLabelText("Stop"));

		await screen.findByText(/The reply was stopped\. Your message is back/);
		expect(box().value).toBe("A counter.");
		expect(screen.queryByText("Thinking")).toBeNull();
		expect(session.runs).toEqual([]);
	});

	test("gives a failed message back with the failure", async () => {
		backend.add();
		backend.runs.push({
			before: [{ type: "RUN_ERROR", message: "the model went away" }],
			finish: false,
		});
		page();
		await ready();

		send("A counter.");

		await screen.findByText(/The reply failed: the model went away/);
		expect(box().value).toBe("A counter.");
	});

	test("keeps a stored run whose stream dropped, without giving it back", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is.", { finish: false }));
		page();
		await ready();

		send("A counter.");

		await screen.findByText(/The connection dropped, but the reply was saved/);
		expect(box().value).toBe("");
		expect(screen.getByText("Here it is.")).toBeTruthy();
		await screen.findByRole("button", { name: "+" });
	});

	test("says a run still held when the wait runs out is pending", async () => {
		backend.add();
		backend.runs.push({
			before: said("m1", "Thinking").events,
			finish: false,
			held: true,
		});
		page();
		await ready();

		send("A counter.");

		await screen.findByText(/still being saved/);
		expect(screen.getByLabelText("Send")).toHaveProperty("disabled", true);
		send("Another.");
		expect(backend.bodies).toHaveLength(1);
	});

	test("lets a reload's check of a pending run go when the page closes", async () => {
		const session = backend.add({ in_flight_run_id: "lost" });
		sessionStorage.setItem(
			`haiku.love.pending.${session.id}`,
			JSON.stringify({ runId: "lost", text: "A counter." }),
		);
		const { unmount } = render(
			<ChatPage base={backend.url} wait={{ ms: 20, attempts: 50 }} />,
		);
		await ready();

		unmount();
		session.in_flight_run_id = null;
		await new Promise((resolve) => setTimeout(resolve, 100));

		expect(loadDraftKey(session.id)).toBeNull();
	});

	test("lets a failed check go when the page closes", async () => {
		const session = backend.add({ in_flight_run_id: "lost" });
		sessionStorage.setItem(
			`haiku.love.pending.${session.id}`,
			JSON.stringify({ runId: "lost", text: "A counter." }),
		);
		const { unmount } = render(
			<ChatPage base={backend.url} wait={{ ms: 20, attempts: 50 }} />,
		);
		await ready();

		unmount();
		backend.failNextGet = 503;
		await new Promise((resolve) => setTimeout(resolve, 100));

		expect(loadDraftKey(session.id)).toBeNull();
	});

	test("lets a load go when the page closes first", async () => {
		backend.add();
		page().unmount();
		backend.failNextGet = 503;
		page().unmount();
		await new Promise((resolve) => setTimeout(resolve, 100));

		expect(document.body.textContent).toBe("");
	});

	test("lets a chosen session's load go when the page closes first", async () => {
		const user = userEvent.setup();
		const slow = backend.add({ title: "Slow", updated_at: "2026-01-01" });
		const counter = backend.add({ title: "Counter", updated_at: "2026-02-01" });
		const { promise, open } = gate();
		backend.readGates.set(slow.id, promise);
		const { unmount } = page();
		await screen.findByRole("button", { name: /Counter/ });
		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: "Slow" }));

		unmount();
		open();
		await new Promise((resolve) => setTimeout(resolve, 50));

		expect(localStorage.getItem("haiku.love.activeSession")).toBe(counter.id);
	});

	test("reconciles a run a reload left pending", async () => {
		const session = backend.add();
		sessionStorage.setItem(
			`haiku.love.pending.${session.id}`,
			JSON.stringify({ runId: "lost", text: "A counter." }),
		);
		page();
		await ready();

		await screen.findByText(/The reply was stopped\. Your message is back/);
		expect(box().value).toBe("A counter.");
	});

	test("clears the app when its run fails after building it", async () => {
		backend.add();
		const build = built("b1", "A counter.", COUNTER);
		backend.runs.push({
			before: [...build.events, { type: "RUN_ERROR", message: "lost" }],
			finish: false,
		});
		page();
		await ready();

		send("A counter.");

		await screen.findByText(/The reply failed: lost/);
		await waitFor(() => expect(screen.queryByTestId("surface")).toBeNull());
	});

	test("puts back the earlier app, with its data, when a later run is undone", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		const build = built("b2", "A greeting.", GREETING);
		backend.runs.push({ before: build.events, gate: gate().promise });
		page();
		await ready();
		send("A counter.");
		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await screen.findByLabelText("Send");

		send("A greeting.");
		await screen.findByRole("button", { name: "Greet" });
		fireEvent.click(screen.getByLabelText("Stop"));

		await screen.findByRole("button", { name: "+" });
		expect(count()).toBe(1);
	});

	test("sends the app's data and the user's presses to the session", async () => {
		const session = backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		page();
		await ready();
		send("A counter.");
		await screen.findByLabelText("Send");

		fireEvent.click(await screen.findByRole("button", { name: "+" }));

		await waitFor(() =>
			expect(backend.live.get(`${session.id}/b1`)?.data).toEqual({ count: 1 }),
		);
		const live = backend.live.get(`${session.id}/b1`);
		expect(live?.presses.map((p) => p.action)).toEqual(["increment"]);
	});

	test("opens a session's app with the data the user left it at", async () => {
		const session = backend.add({ state: { app: COUNTER, app_id: "a1" } });
		backend.live.set(`${session.id}/a1`, { data: { count: 4 }, presses: [] });

		page();

		await screen.findByRole("button", { name: "+" });
		expect(count()).toBe(4);
	});

	test("sends a message only once the app's data is written", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		backend.runs.push({});
		page();
		await ready();
		send("A counter.");
		await screen.findByLabelText("Send");

		const written = gate();
		backend.liveGate = written.promise;

		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await waitFor(() => expect(count()).toBe(1));
		send("What did I do?");
		await waitFor(() => expect(backend.liveWrites).toHaveLength(1));
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(backend.bodies).toHaveLength(1);
		written.open();

		await waitFor(() => expect(backend.bodies).toHaveLength(2));
	});

	test("keeps a press made during a turn that is stopped", async () => {
		const session = backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		backend.runs.push({ gate: gate().promise });
		page();
		await ready();
		send("A counter.");
		await screen.findByLabelText("Send");
		send("Wait.");

		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await waitFor(() =>
			expect(backend.live.get(`${session.id}/b1`)?.presses).toHaveLength(1),
		);
		fireEvent.click(screen.getByLabelText("Stop"));
		await screen.findByLabelText("Send");

		expect(count()).toBe(1);
		expect(backend.live.get(`${session.id}/b1`)?.data).toEqual({ count: 1 });
	});

	test("stops a message still waiting for the app's data to be written", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		page();
		await ready();
		send("A counter.");
		await screen.findByLabelText("Send");
		const written = gate();
		backend.liveGate = written.promise;
		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await waitFor(() => expect(backend.liveWrites).toHaveLength(1));

		send("What did I do?");
		fireEvent.click(await screen.findByLabelText("Stop"));
		written.open();

		await screen.findByLabelText("Send");
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(backend.bodies).toHaveLength(1);
		expect(box().value).toBe("What did I do?");
	});

	test("a session read that lands late keeps newer data for the app", async () => {
		const session = backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		backend.runs.push({});
		const build = built("b2", "A greeting.", GREETING);
		backend.runs.push({ before: build.events, gate: gate().promise });
		page();
		await ready();
		send("A counter.");
		await screen.findByLabelText("Send");
		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await waitFor(() =>
			expect(backend.live.get(`${session.id}/b1`)?.data).toEqual({ count: 1 }),
		);
		const read = gate();
		backend.readGates.set(session.id, read.promise);
		send("Hi.");
		await waitFor(() => expect(backend.bodies).toHaveLength(2));
		await new Promise((resolve) => setTimeout(resolve, 50));
		// Once Markdown loads, "+" renders as an empty list: the first button is the increment.
		fireEvent.click(
			within(screen.getByTestId("surface")).getAllByRole("button")[0],
		);
		await waitFor(() => expect(count()).toBe(2));
		read.open();
		backend.readGates.delete(session.id);
		await screen.findByLabelText("Send");

		send("A greeting.");
		await screen.findByRole("button", { name: "Greet" });
		fireEvent.click(screen.getByLabelText("Stop"));

		await waitFor(() => expect(count()).toBe(2));
	});

	test("keeps the message when the app's data cannot be written", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		page();
		await ready();
		send("A counter.");
		await screen.findByLabelText("Send");
		backend.failLive = 2;

		fireEvent.click(await screen.findByRole("button", { name: "+" }));
		await screen.findByText(/could not be saved: the store is away/);
		send("What did I do?");

		await screen.findByText(/the message was not sent/);
		expect(backend.liveWrites).toHaveLength(2);
		expect(backend.bodies).toHaveLength(1);
		expect(box().value).toBe("What did I do?");
	});

	test("takes the agent's steps on the app the user sees, and answers with the data", async () => {
		const session = backend.add();
		const answered = gate();
		const build = built("b1", "A counter.", COUNTER);
		backend.runs.push({
			before: [...build.events, steps("b1", ["increment", "increment"])],
			gate: answered.promise,
		});
		page();
		await ready();

		send("A counter.");

		await waitFor(() => expect(backend.answers).toHaveLength(1));
		expect(backend.answers[0]).toEqual({
			session: session.id,
			command: "c1",
			body: { start: { count: 0 }, states: [{ count: 1 }, { count: 2 }] },
		});
		expect(count()).toBe(2);
		await waitFor(() =>
			expect(backend.live.get(`${session.id}/b1`)?.data).toEqual({ count: 2 }),
		);
		expect(backend.live.get(`${session.id}/b1`)?.presses).toEqual([]);
		answered.open();
	});

	test("answers with the step that failed", async () => {
		backend.add({ state: { app: COUNTER, app_id: "a1" } });
		backend.runs.push({
			before: [steps("a1", ["increment", "nope"])],
			gate: gate().promise,
		});
		page();
		await ready();

		send("Try it.");

		await waitFor(() => expect(backend.answers).toHaveLength(1));
		expect(backend.answers[0].body).toEqual({
			start: { count: 0 },
			states: [{ count: 1 }],
			failure: "no component sends 'nope'",
		});
	});

	test("stops the agent's steps when the user stops the reply", async () => {
		backend.add({ state: { app: COUNTER, app_id: "a1" } });
		backend.runs.push({
			before: [steps("a1", ["increment", "increment"])],
			gate: gate().promise,
		});
		page(300);
		await ready();

		send("Try it.");
		await waitFor(() => expect(count()).toBe(1));
		fireEvent.click(screen.getByLabelText("Stop"));

		await new Promise((resolve) => setTimeout(resolve, 400));
		expect(count()).toBe(1);
		expect(backend.answers).toEqual([]);
	});

	test("answers steps for an app that is not on screen at once", async () => {
		backend.add({ state: { app: COUNTER, app_id: "a1" } });
		backend.runs.push({
			before: [steps("b9", ["increment"])],
			gate: gate().promise,
		});
		page();
		await ready();

		send("Try it.");

		await waitFor(() => expect(backend.answers).toHaveLength(1));
		expect(backend.answers[0].body).toEqual({
			states: [],
			failure: "another app is on screen",
		});
		await screen.findByTestId("surface");
		expect(count()).toBe(0);
	});

	test("answers that it ran out of time when the preview never opens", async () => {
		backend.add({ state: { app: { data: {} }, app_id: "a1" } });
		backend.runs.push({
			before: [steps("a1", ["increment"], 0.1)],
			gate: gate().promise,
		});
		page();
		await ready();

		send("Try it.");

		await waitFor(() => expect(backend.answers).toHaveLength(1));
		expect(backend.answers[0].body).toEqual({
			states: [],
			failure: "ran out of time",
		});
	});

	test("leaves steps unanswered when the user stops the reply before the preview opens", async () => {
		backend.add({ state: { app: { data: {} }, app_id: "a1" } });
		page();
		await ready();
		backend.runs.push({
			before: [steps("a1", ["increment"], 1)],
			gate: gate().promise,
		});

		send("Try it.");
		await new Promise((resolve) => setTimeout(resolve, 100));
		fireEvent.click(screen.getByLabelText("Stop"));

		await new Promise((resolve) => setTimeout(resolve, 1_200));
		expect(backend.answers).toEqual([]);
	});

	test("takes no step past the deadline, and answers with the steps taken", async () => {
		backend.add({ state: { app: COUNTER, app_id: "a1" } });
		page(300);
		await ready();
		backend.runs.push({
			before: [steps("a1", ["increment", "increment"], 0.5)],
			gate: gate().promise,
		});

		send("Try it.");

		await waitFor(() => expect(backend.answers).toHaveLength(1));
		expect(backend.answers[0].body).toEqual({
			start: { count: 0 },
			states: [{ count: 1 }],
			failure: "ran out of time",
		});
		expect(count()).toBe(1);
	});

	test("leaves other custom events alone", async () => {
		backend.add({ state: { app: COUNTER, app_id: "a1" } });
		const answer = said("m1", "Done.");
		backend.runs.push({
			before: [
				{ ...steps("a1", ["increment"]), name: "progress" },
				...answer.events,
			],
			commit: {
				messages: [answer.message],
				state: { app: COUNTER, app_id: "a1" },
			},
		});
		page();
		await ready();

		send("Try it.");

		await screen.findByText("Done.");
		await screen.findByTestId("surface");
		expect(count()).toBe(0);
		expect(backend.answers).toEqual([]);
	});

	test("says when the answer to the agent's steps could not be sent", async () => {
		backend.add({ state: { app: COUNTER, app_id: "a1" } });
		backend.failAnswer = true;
		backend.runs.push({
			before: [steps("a1", ["increment"])],
			gate: gate().promise,
		});
		page();
		await ready();

		send("Try it.");

		await screen.findByText(/The agent's steps could not be reported/);
	});

	test("opens the remembered session, with its app", async () => {
		backend.add({ updated_at: "2026-02-01" });
		const remembered = backend.add({ state: { app: COUNTER } });
		localStorage.setItem("haiku.love.activeSession", remembered.id);

		page();

		await screen.findByRole("button", { name: "+" });
	});

	test("runs the app's file calls on the session's files", async () => {
		const notes = reference("notes");
		const session = backend.add({ state: { app: notes, app_id: "a1" } });
		backend.files.set(`${session.id}/notes.txt`, "kept");
		page();
		await ready();

		fireEvent.click(await screen.findByRole("button", { name: "Load" }));

		await waitFor(() =>
			expect(screen.getByRole("textbox", { name: "" })).toHaveProperty(
				"value",
				"kept",
			),
		);
		fireEvent.input(screen.getByRole("textbox", { name: "" }), {
			target: { value: "changed" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(backend.files.get(`${session.id}/notes.txt`)).toBe("changed"),
		);
	});

	test("runs open() on the session's files", async () => {
		const notes = reference("notes");
		const opened: App = {
			...notes,
			handlers: {
				save: "def handle(state, event):\n    with open('/files/notes.txt', 'w') as f:\n        f.write(event['note'])\n    return state\n",
				load: "def handle(state, event):\n    with open('/files/notes.txt') as f:\n        return {**state, 'note': f.read()}\n",
			},
		};
		const session = backend.add({ state: { app: opened, app_id: "a1" } });
		backend.files.set(`${session.id}/notes.txt`, "kept");
		page();
		await ready();

		fireEvent.click(await screen.findByRole("button", { name: "Load" }));
		const field = screen.getByRole("textbox", { name: "" });
		await waitFor(() => expect(field).toHaveProperty("value", "kept"));
		fireEvent.input(field, { target: { value: "new" } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));

		await waitFor(() =>
			expect(backend.files.get(`${session.id}/notes.txt`)).toBe("new"),
		);
	});

	test("runs the app's fetch through the backend", async () => {
		const weather = reference("weather");
		backend.add({ state: { app: weather, app_id: "a1" } });
		backend.pages.set("https://weather.example/Athens", "Sunny");
		page();
		await ready();

		fireEvent.input(await screen.findByRole("textbox", { name: "" }), {
			target: { value: "Athens" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Check" }));

		await within(screen.getByTestId("surface")).findByText("Sunny");
	});

	test("starts a session when there is none", async () => {
		page();
		await ready();

		expect(backend.sessions.size).toBe(1);
	});

	test("says why the sessions could not be loaded", async () => {
		backend.add();
		backend.failNextGet = 503;

		page();

		await screen.findByText(/could not be loaded: the store is away/);
	});

	test("says when a finished run's session could not be reloaded", async () => {
		backend.add();
		backend.runs.push(buildRun(COUNTER, "Here it is."));
		page();
		await ready();

		backend.failNextGet = 503;
		send("A counter.");

		await screen.findByText(/could not be reloaded: the store is away/);
	});

	test("says when a dropped run could not be checked", async () => {
		backend.add();
		backend.runs.push({ before: said("m1", "Thinking").events, finish: false });
		page();
		await ready();

		backend.failNextGet = 503;
		send("A counter.");

		await screen.findByText(/not known yet: the store is away/);
	});

	test("sends on Enter, breaks a line on Shift+Enter, and keeps the draft", async () => {
		backend.add();
		const first = page();
		await ready();
		type("A counter");

		fireEvent.keyDown(box(), { key: "Enter", shiftKey: true });
		expect(backend.bodies).toEqual([]);
		fireEvent.keyDown(box(), { key: "a" });
		first.unmount();
		page();
		await ready();

		expect(box().value).toBe("A counter");
		fireEvent.click(screen.getByLabelText("Send"));
		await waitFor(() => expect(backend.bodies).toHaveLength(1));
	});

	test("switches to an empty session and clears the app", async () => {
		const user = userEvent.setup();
		const other = backend.add({ title: "Empty", updated_at: "2026-01-01" });
		backend.add({
			title: "Counter",
			state: { app: COUNTER },
			updated_at: "2026-02-01",
		});
		page();
		await screen.findByRole("button", { name: "+" });

		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: "Empty" }));

		await screen.findByRole("button", { name: /Empty/ });
		await waitFor(() => expect(screen.queryByTestId("surface")).toBeNull());
		expect(localStorage.getItem("haiku.love.activeSession")).toBe(other.id);
	});

	test("keeps the last chosen session when an earlier choice loads after it", async () => {
		const user = userEvent.setup();
		const slow = backend.add({ title: "Slow", updated_at: "2026-01-01" });
		const quick = backend.add({ title: "Quick", updated_at: "2026-01-02" });
		backend.add({ title: "Counter", updated_at: "2026-02-01" });
		const { promise, open } = gate();
		backend.readGates.set(slow.id, promise);
		page();
		await screen.findByRole("button", { name: /Counter/ });

		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: "Slow" }));
		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: "Quick" }));
		await screen.findByRole("button", { name: /Quick/ });
		open();
		await new Promise((resolve) => setTimeout(resolve, 50));

		expect(screen.getByRole("button", { name: /Quick/ })).toBeTruthy();
		expect(localStorage.getItem("haiku.love.activeSession")).toBe(quick.id);
	});

	test("starts, renames, downloads from and deletes sessions", async () => {
		const user = userEvent.setup();
		const first = backend.add({ title: "Counter", state: { app: COUNTER } });
		page();
		await screen.findByRole("button", { name: "+" });
		const menu = () =>
			screen.getByRole("button", { name: /^(Counter|Groceries|New session)/ });

		await user.click(menu());
		const download = await screen.findByRole("menuitem", { name: /Download/ });
		expect(download.getAttribute("href")).toBe(
			`${backend.url}/api/sessions/${first.id}/app`,
		);
		await user.click(screen.getByRole("menuitem", { name: /Rename/ }));
		const title = await screen.findByRole("textbox", { name: "Session title" });
		await user.clear(title);
		await user.type(title, "Groceries");
		await user.click(screen.getByRole("button", { name: "Save" }));
		await screen.findByRole("button", { name: /Groceries/ });
		expect(first.title).toBe("Groceries");

		await user.click(menu());
		await user.click(await screen.findByRole("menuitem", { name: /Delete/ }));
		let dialog = await screen.findByRole("dialog");
		await user.click(within(dialog).getByRole("button", { name: "Keep it" }));
		expect(backend.sessions.has(first.id)).toBe(true);
		await user.click(menu());
		await user.click(await screen.findByRole("menuitem", { name: /Delete/ }));
		dialog = await screen.findByRole("dialog");
		await user.click(
			within(dialog).getByRole("button", { name: "Delete the session" }),
		);

		await waitFor(() => expect(backend.sessions.has(first.id)).toBe(false));
		await screen.findByRole("button", { name: /New session/ });
		expect(backend.sessions.size).toBe(1);

		await user.click(menu());
		// The action comes before the list, which holds a session of the same title.
		const [start] = await screen.findAllByRole("menuitem", {
			name: /New session/,
		});
		await user.click(start);
		await waitFor(() => expect(backend.sessions.size).toBe(2));
		expect(screen.queryByRole("menuitem", { name: /Download/ })).toBeNull();
	});

	test("deleting a session opens the next one", async () => {
		const user = userEvent.setup();
		backend.add({ title: "Older", updated_at: "2026-01-01" });
		const newer = backend.add({ title: "Newer", updated_at: "2026-02-01" });
		page();
		await screen.findByRole("button", { name: /Newer/ });

		await user.click(screen.getByRole("button", { name: /Newer/ }));
		await user.click(await screen.findByRole("menuitem", { name: /Delete/ }));
		await user.click(
			within(await screen.findByRole("dialog")).getByRole("button", {
				name: "Delete the session",
			}),
		);

		await screen.findByRole("button", { name: /Older/ });
		expect(backend.sessions.has(newer.id)).toBe(false);
	});

	test("closes the rename dialog on Escape and keeps an empty title out", async () => {
		const user = userEvent.setup();
		const session = backend.add({ title: "Counter" });
		page();
		await screen.findByRole("button", { name: /Counter/ });

		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: /Rename/ }));
		const title = await screen.findByRole("textbox", { name: "Session title" });
		await user.clear(title);
		await user.type(title, "{Enter}");
		expect(screen.getByRole("dialog")).toBeTruthy();
		await user.keyboard("{Escape}");

		await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
		expect(session.title).toBe("Counter");
	});

	test("shows a delete that failed", async () => {
		const user = userEvent.setup();
		const session = backend.add({ title: "Counter" });
		page();
		await screen.findByRole("button", { name: /Counter/ });
		backend.sessions.delete(session.id);

		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: /Delete/ }));
		await user.click(
			within(await screen.findByRole("dialog")).getByRole("button", {
				name: "Delete the session",
			}),
		);

		await screen.findByText(`no session ${session.id}`);
	});

	test("shows a menu action that failed", async () => {
		const user = userEvent.setup();
		const session = backend.add({ title: "Counter" });
		page();
		await screen.findByRole("button", { name: /Counter/ });
		backend.sessions.delete(session.id);

		await user.click(screen.getByRole("button", { name: /Counter/ }));
		await user.click(await screen.findByRole("menuitem", { name: /Rename/ }));
		await user.click(await screen.findByRole("button", { name: "Save" }));

		await screen.findByText(`no session ${session.id}`);
	});
});
