// @vitest-environment jsdom

import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { pathToFileURL } from "node:url";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import { listApps } from "@/lib/apps";
import { Chat } from "./Chat";

// Tests run from frontend/.
const APPS = listApps(pathToFileURL(`${process.cwd()}/../`));

function reference(name: string) {
	const found = APPS.find((a) => a.group === "eval" && a.name === name);
	if (found === undefined) throw new Error(`no reference app ${name}`);
	return found.app;
}

type Reply =
	| { events: object[] }
	| { status: number }
	| { held: Promise<object[]> };

interface Agent {
	url: string;
	bodies: Record<string, unknown>[];
}

const servers: Server[] = [];

/** An AG-UI endpoint answering each run with the next reply: its events, an HTTP status, or events sent once released. */
async function agent(...replies: Reply[]): Promise<Agent> {
	const bodies: Record<string, unknown>[] = [];
	const server = createServer((request, response) => {
		let text = "";
		request.on("data", (chunk) => {
			text += chunk;
		});
		request.on("end", async () => {
			const body = JSON.parse(text);
			bodies.push(body);
			const reply = replies[bodies.length - 1];
			if ("status" in reply) {
				response.writeHead(reply.status).end();
				return;
			}
			const events = "held" in reply ? await reply.held : reply.events;
			response.writeHead(200, { "content-type": "text/event-stream" });
			const ids = { threadId: body.threadId, runId: body.runId };
			for (const event of [{ type: "RUN_STARTED", ...ids }, ...events]) {
				response.write(`data: ${JSON.stringify(event)}\n\n`);
			}
			response.end();
		});
	});
	servers.push(server);
	await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
	const { port } = server.address() as AddressInfo;
	return { url: `http://127.0.0.1:${port}/agent`, bodies };
}

function built(app: unknown): Reply {
	return {
		events: [
			{ type: "STATE_SNAPSHOT", snapshot: { app } },
			{ type: "RUN_FINISHED", threadId: "t", runId: "r" },
		],
	};
}

function said(text: string): object[] {
	return [
		{ type: "TEXT_MESSAGE_START", messageId: "m", role: "assistant" },
		{ type: "TEXT_MESSAGE_CONTENT", messageId: "m", delta: text },
		{ type: "TEXT_MESSAGE_END", messageId: "m" },
	];
}

function failed(message: string): Reply {
	return { events: [{ type: "RUN_ERROR", message }] };
}

afterEach(async () => {
	cleanup();
	await Promise.all(
		servers
			.splice(0)
			.map((server) => new Promise((resolve) => server.close(resolve))),
	);
});

async function ready() {
	await waitFor(() =>
		expect(screen.queryByText("Starting the sandbox…")).toBeNull(),
	);
}

function send(text: string) {
	fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
		target: { value: text },
	});
	fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

function state() {
	return JSON.parse(screen.getByTestId("state").textContent ?? "");
}

describe("Chat", () => {
	test("opens the app a run builds", async () => {
		const { url, bodies } = await agent(built(reference("counter")));
		render(<Chat url={url} />);
		await ready();

		send("A counter.");
		fireEvent.click(await screen.findByRole("button", { name: "+" }));

		await waitFor(() => expect(state()).toEqual({ count: 1 }));
		expect(screen.getByText("A counter.")).toBeTruthy();
		expect(screen.getByText("Built the app.")).toBeTruthy();
		expect(bodies[0].messages).toMatchObject([
			{ role: "user", content: "A counter." },
		]);
	});

	test("shows a question the builder asks", async () => {
		const { url } = await agent({
			events: [
				...said("What should it count?"),
				{ type: "RUN_FINISHED", threadId: "t", runId: "r" },
			],
		});
		render(<Chat url={url} />);
		await ready();

		send("A counter.");

		await screen.findByText("What should it count?");
		expect(screen.queryByTestId("surface")).toBeNull();
	});

	test("shows the builder's explanation of a failed build", async () => {
		const { url } = await agent({
			events: [
				...said("The build failed: action 'add' has no handler."),
				{ type: "RUN_FINISHED", threadId: "t", runId: "r" },
			],
		});
		render(<Chat url={url} />);
		await ready();

		send("A todo list.");

		await screen.findByText("The build failed: action 'add' has no handler.");
	});

	test("shows why a run failed", async () => {
		const { url } = await agent(failed("action 'add' has no handler"));
		render(<Chat url={url} />);
		await ready();

		send("A todo list.");

		await screen.findByText("action 'add' has no handler");
		await waitFor(() =>
			expect(screen.queryByText("Building the app…")).toBeNull(),
		);
		expect(
			screen.getByRole("list", { name: "Messages" }).children,
		).toHaveLength(2);
		expect(screen.queryByTestId("surface")).toBeNull();
	});

	test("shows a request that did not reach the builder", async () => {
		const { url } = await agent({ status: 500 });
		render(<Chat url={url} />);
		await ready();

		send("A counter.");

		await screen.findByText(/500/);
		fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
			target: { value: "A counter." },
		});
		expect(
			(screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
				.disabled,
		).toBe(false);
	});

	test("waits for a run before the next message", async () => {
		let release: (events: object[]) => void = () => {};
		const held = new Promise<object[]>((resolve) => {
			release = resolve;
		});
		const { url } = await agent({ held });
		render(<Chat url={url} />);
		await ready();

		send("A counter.");

		await screen.findByText("Building the app…");
		expect(
			(screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
				.disabled,
		).toBe(true);
		release((built(reference("counter")) as { events: object[] }).events);
		await screen.findByRole("button", { name: "+" });
		expect(screen.queryByText("Building the app…")).toBeNull();
	});

	test("replaces the app on screen with the next one built", async () => {
		const { url } = await agent(
			built(reference("counter")),
			built(reference("greeting")),
		);
		render(<Chat url={url} />);
		await ready();
		send("A counter.");
		await screen.findByRole("button", { name: "+" });

		send("A greeting.");

		await waitFor(() => expect(state()).toEqual({ name: "", greeting: "" }));
		expect(screen.queryByRole("button", { name: "+" })).toBeNull();
	});

	test("drops a run that ends after leaving the chat", async () => {
		let release: (events: object[]) => void = () => {};
		const held = new Promise<object[]>((resolve) => {
			release = resolve;
		});
		const { url } = await agent({ held });
		const { unmount } = render(<Chat url={url} />);
		await ready();
		send("A counter.");
		await screen.findByText("Building the app…");

		unmount();
		release((built(reference("counter")) as { events: object[] }).events);
		await new Promise((resolve) => setTimeout(resolve, 300));

		expect(document.body.textContent).toBe("");
	});

	test("sends nothing without a message", async () => {
		const { url } = await agent();
		render(<Chat url={url} />);
		await ready();

		send("   ");

		expect(
			(screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
				.disabled,
		).toBe(true);
	});
});
