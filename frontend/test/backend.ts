import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";

type Json = Record<string, unknown>;

export interface StoredSession {
	id: string;
	title: string;
	created_at: string;
	updated_at: string;
	messages: Json[];
	state: Json;
	runs: string[];
	in_flight_run_id: string | null;
}

/**
 * One run's script. The server sends RUN_STARTED, then `before`, waits for
 * `gate`, stores the turn when `commit` is given (and sends the stored state
 * as a snapshot), then sends `after` and RUN_FINISHED unless `finish` is
 * false. `held` keeps the session held once the stream ends.
 */
export interface Run {
	before?: object[];
	gate?: Promise<void>;
	commit?: { messages: Json[]; state: Json };
	after?: object[];
	finish?: boolean;
	held?: boolean;
}

/** A builder server in memory: the session routes, and a chat stream that plays scripted runs. */
export class FakeBackend {
	sessions = new Map<string, StoredSession>();
	runs: Run[] = [];
	bodies: Json[] = [];
	// The next session read fails with this status, once.
	failNextGet: number | null = null;
	// A session's reads wait for its gate.
	readGates = new Map<string, Promise<void>>();
	// Each app's live data and presses, by "session/app", and every live write as sent.
	live = new Map<string, { data?: Json; presses: Json[] }>();
	liveWrites: Json[] = [];
	// This many of the next live writes fail.
	failLive = 0;
	// Live writes answer once this gate opens.
	liveGate: Promise<void> = Promise.resolve();
	// Each answer to the agent's steps, and whether the next ones are refused.
	answers: { session: string; command: string; body: Json }[] = [];
	failAnswer = false;
	// Each session's files, by "session/name", for its app on screen.
	files = new Map<string, string>();
	// What fetch and complete answer: a body by URL and a reply by prompt. Anything else fails.
	pages = new Map<string, string>();
	replies = new Map<string, string>();
	private server: Server | null = null;
	private count = 0;
	url = "";

	add(session: Partial<StoredSession> = {}): StoredSession {
		this.count += 1;
		const stored: StoredSession = {
			id: `s${this.count}`,
			title: "New session",
			created_at: `2026-01-0${this.count}`,
			updated_at: `2026-01-0${this.count}`,
			messages: [],
			state: {},
			runs: [],
			in_flight_run_id: null,
			...session,
		};
		this.sessions.set(stored.id, stored);
		return stored;
	}

	async start(): Promise<void> {
		this.server = createServer((request, response) => {
			let text = "";
			request.on("data", (chunk) => {
				text += chunk;
			});
			request.on("end", () => {
				this.handle(request.method ?? "GET", request.url ?? "", text, response);
			});
		});
		await new Promise<void>((resolve) =>
			this.server?.listen(0, "127.0.0.1", resolve),
		);
		const { port } = this.server.address() as AddressInfo;
		this.url = `http://127.0.0.1:${port}`;
	}

	async stop(): Promise<void> {
		this.server?.closeAllConnections();
		await new Promise((resolve) => this.server?.close(resolve));
	}

	private json(
		response: import("node:http").ServerResponse,
		status: number,
		body?: unknown,
	) {
		response.writeHead(status, { "content-type": "application/json" });
		response.end(body === undefined ? undefined : JSON.stringify(body));
	}

	private handle(
		method: string,
		url: string,
		text: string,
		response: import("node:http").ServerResponse,
	) {
		if (url === "/v1/chat/stream") {
			this.stream(JSON.parse(text), response);
			return;
		}
		if (url === "/api/sessions") {
			if (method === "POST") {
				const { id, title, created_at, updated_at } = this.add();
				this.json(response, 201, { id, title, created_at, updated_at });
				return;
			}
			const summaries = [...this.sessions.values()]
				.sort((a, b) => b.updated_at.localeCompare(a.updated_at))
				.map(({ id, title, created_at, updated_at }) => ({
					id,
					title,
					created_at,
					updated_at,
				}));
			this.json(response, 200, { sessions: summaries });
			return;
		}
		const [path, query = ""] = url.split("?");
		const [, , , rawId, rest, app] = path.split("/");
		const session = this.sessions.get(decodeURIComponent(rawId));
		if (session === undefined) {
			this.json(response, 404, { detail: `no session ${rawId}` });
			return;
		}
		if (rest === "fetch" || rest === "complete") {
			this.hostCall(session, rest, JSON.parse(text), response);
		} else if (rest === "files") {
			this.file(session, method, app, query, text, response);
		} else if (rest === "steps") {
			if (this.failAnswer) {
				this.json(response, 404, { detail: "no command waits" });
				return;
			}
			this.answers.push({
				session: session.id,
				command: decodeURIComponent(app),
				body: JSON.parse(text),
			});
			response.writeHead(204).end();
		} else if (rest === "live") {
			const body = JSON.parse(text) as { data?: Json; presses: Json[] };
			this.liveWrites.push(body);
			if (this.failLive > 0) {
				this.failLive -= 1;
				this.json(response, 503, { detail: "the store is away" });
				return;
			}
			const key = `${session.id}/${decodeURIComponent(app)}`;
			const stored = this.live.get(key) ?? { presses: [] };
			const known = new Set(stored.presses.map((p) => p.id));
			this.live.set(key, {
				data: body.data ?? stored.data,
				presses: [
					...stored.presses,
					...body.presses.filter((p) => !known.has(p.id)),
				],
			});
			void this.liveGate.then(() => response.writeHead(204).end());
		} else if (rest === "app") {
			this.json(response, 200, session.state.app);
		} else if (method === "PATCH") {
			session.title = JSON.parse(text).title;
			this.json(response, 200, session);
		} else if (method === "DELETE") {
			this.sessions.delete(session.id);
			response.writeHead(204).end();
		} else if (this.failNextGet !== null) {
			const status = this.failNextGet;
			this.failNextGet = null;
			this.json(response, status, { detail: "the store is away" });
		} else {
			const live = this.live.get(`${session.id}/${session.state.app_id}`);
			void (this.readGates.get(session.id) ?? Promise.resolve()).then(() =>
				this.json(response, 200, { ...session, live_data: live?.data ?? null }),
			);
		}
	}

	/** fetch and complete, for the app on screen only. */
	private hostCall(
		session: StoredSession,
		route: "fetch" | "complete",
		body: Json,
		response: import("node:http").ServerResponse,
	) {
		if (body.app_id !== session.state.app_id) {
			this.json(response, 409, {
				error: "OSError",
				detail: "the session shows another app",
			});
			return;
		}
		const [answers, asked, key] =
			route === "fetch"
				? [this.pages, body.url as string, "body"]
				: [this.replies, body.prompt as string, "reply"];
		const answer = answers.get(asked);
		if (answer === undefined) {
			this.json(response, 502, {
				error: "ConnectionError",
				detail: `no answer for ${asked}`,
			});
			return;
		}
		this.json(response, 200, { [key]: answer });
	}

	/** The files routes, for the app on screen only. */
	private file(
		session: StoredSession,
		method: string,
		rawName: string | undefined,
		query: string,
		text: string,
		response: import("node:http").ServerResponse,
	) {
		if (new URLSearchParams(query).get("app") !== session.state.app_id) {
			this.json(response, 409, { detail: "the session shows another app" });
			return;
		}
		const prefix = `${session.id}/`;
		if (rawName === undefined) {
			const files = Object.fromEntries(
				[...this.files]
					.filter(([key]) => key.startsWith(prefix))
					.map(([key, content]) => [key.slice(prefix.length), content]),
			);
			this.json(response, 200, { files });
			return;
		}
		const key = prefix + decodeURIComponent(rawName);
		if (method === "PUT") {
			this.files.set(key, text);
			response.writeHead(204).end();
		} else if (this.files.has(key)) {
			response.writeHead(200, { "content-type": "text/plain" });
			response.end(this.files.get(key));
		} else {
			this.json(response, 404, { detail: "no such file" });
		}
	}

	private async stream(
		body: Json,
		response: import("node:http").ServerResponse,
	) {
		this.bodies.push(body);
		const run = this.runs.shift() ?? {};
		const session = this.sessions.get(body.threadId as string) as StoredSession;
		const runId = body.runId as string;
		session.in_flight_run_id = runId;
		let ended = false;
		const end = () => {
			if (ended) return;
			ended = true;
			if (!run.held) session.in_flight_run_id = null;
		};
		// A client leaving before the commit stores nothing.
		response.on("close", () => {
			if (!response.writableEnded) end();
		});
		response.writeHead(200, { "content-type": "text/event-stream" });
		// Each event follows a keep-alive comment, as the backend sends during a quiet run.
		const send = (event: object) => {
			if (!response.destroyed)
				response.write(`: keepalive\n\ndata: ${JSON.stringify(event)}\n\n`);
		};
		const ids = { threadId: body.threadId, runId };
		send({ type: "RUN_STARTED", ...ids });
		for (const event of run.before ?? []) send(event);
		await run.gate;
		if (run.commit && !ended) {
			const messages = body.messages as Json[];
			session.messages.push(
				messages[messages.length - 1],
				...run.commit.messages,
			);
			session.state = run.commit.state;
			session.runs.push(runId);
			send({ type: "STATE_SNAPSHOT", snapshot: run.commit.state });
		}
		for (const event of run.after ?? []) send(event);
		if (run.finish !== false) send({ type: "RUN_FINISHED", ...ids });
		end();
		response.end();
	}
}

/** The events of an assistant message, and the message as stored. */
export function said(
	id: string,
	text: string,
): { events: object[]; message: Json } {
	return {
		events: [
			{ type: "TEXT_MESSAGE_START", messageId: id, role: "assistant" },
			{ type: "TEXT_MESSAGE_CONTENT", messageId: id, delta: text },
			{ type: "TEXT_MESSAGE_END", messageId: id },
		],
		message: { id, role: "assistant", content: text },
	};
}

/** The events of a change_app call that made `app`, and its messages as stored. */
export function built(
	id: string,
	request: string,
	app: unknown,
): { events: object[]; messages: Json[] } {
	const args = JSON.stringify({ request });
	const result = "The app is on screen.";
	return {
		events: [
			{
				type: "TOOL_CALL_START",
				toolCallId: id,
				toolCallName: "change_app",
				parentMessageId: `m-${id}`,
			},
			{ type: "TOOL_CALL_ARGS", toolCallId: id, delta: args },
			{ type: "TOOL_CALL_END", toolCallId: id },
			{
				type: "TOOL_CALL_RESULT",
				messageId: `r-${id}`,
				toolCallId: id,
				content: result,
				role: "tool",
			},
			{ type: "STATE_SNAPSHOT", snapshot: { app, app_id: id } },
		],
		messages: [
			{
				id: `m-${id}`,
				role: "assistant",
				toolCalls: [
					{
						id,
						type: "function",
						function: { name: "change_app", arguments: args },
					},
				],
			},
			{ id: `r-${id}`, role: "tool", toolCallId: id, content: result },
		],
	};
}
