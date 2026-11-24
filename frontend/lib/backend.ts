import type { Message } from "@ag-ui/client";
import type { State } from "./app";
import type { LiveWrite } from "./live";

/** What the app did with the agent's steps: its data before them, unless it took none, its data after each, and why they stopped early. */
export interface Answer {
	start?: State;
	states: State[];
	failure?: string;
}

export interface SessionSummary {
	id: string;
	title: string;
	created_at: string;
	updated_at: string;
}

export interface Session extends SessionSummary {
	messages: Message[];
	state: Record<string, unknown>;
	runs: string[];
	in_flight_run_id: string | null;
	/** The data of the session's app in the user's preview, or null for its initial data. */
	live_data: State | null;
}

export type RunOutcome = "stored" | "not-stored" | "pending";

/** A host call the backend refused or could not make, as the Python exception `type`. */
export class HostCallFailed extends Error {
	constructor(
		readonly type: string,
		message: string,
	) {
		super(message);
	}
}

// The JSON body of a response, or an Error naming why there is none: the
// `detail` a failure carries, else its status.
export async function decoded<T>(response: Response): Promise<T> {
	const text = await response.text();
	let data: unknown;
	try {
		data = JSON.parse(text);
	} catch {
		if (!response.ok)
			throw new Error(`${response.status} ${response.statusText}`.trim());
		throw new Error("the response is not JSON");
	}
	if (!response.ok) {
		const body = data as { detail?: unknown } | null;
		throw new Error(
			String(body?.detail ?? "") ||
				`${response.status} ${response.statusText}`.trim(),
		);
	}
	return data as T;
}

/** The builder's server at `base`: its chat stream and its sessions. */
export class Backend {
	constructor(
		readonly base: string,
		// How long `reconcile` waits for a run to let go of its session.
		readonly wait = { ms: 500, attempts: 120 },
	) {}

	get streamUrl(): string {
		return `${this.base}/v1/chat/stream`;
	}

	private session(id: string): string {
		return `${this.base}/api/sessions/${encodeURIComponent(id)}`;
	}

	appUrl(id: string): string {
		return `${this.session(id)}/app`;
	}

	async list(): Promise<SessionSummary[]> {
		const body = await decoded<{ sessions: SessionSummary[] }>(
			await fetch(`${this.base}/api/sessions`),
		);
		return body.sessions;
	}

	async create(): Promise<SessionSummary> {
		return decoded(
			await fetch(`${this.base}/api/sessions`, { method: "POST" }),
		);
	}

	async get(id: string): Promise<Session> {
		return decoded(await fetch(this.session(id)));
	}

	async rename(id: string, title: string): Promise<Session> {
		return decoded(
			await fetch(this.session(id), {
				method: "PATCH",
				headers: { "content-type": "application/json" },
				body: JSON.stringify({ title }),
			}),
		);
	}

	/** Sets the live data of one of the session's apps and adds the user's presses on it. */
	async putLive(id: string, app: string, body: LiveWrite): Promise<void> {
		const response = await fetch(
			`${this.session(id)}/live/${encodeURIComponent(app)}`,
			{
				method: "PUT",
				headers: { "content-type": "application/json" },
				body: JSON.stringify(body),
			},
		);
		if (!response.ok) await decoded(response);
	}

	/** Answers the agent's steps `command` with what the app did. */
	async answerSteps(
		id: string,
		command: string,
		answer: Answer,
	): Promise<void> {
		const response = await fetch(
			`${this.session(id)}/steps/${encodeURIComponent(command)}`,
			{
				method: "POST",
				headers: { "content-type": "application/json" },
				body: JSON.stringify(answer),
			},
		);
		if (!response.ok) await decoded(response);
	}

	private file(id: string, app: string, name = ""): string {
		const path = name ? `/${encodeURIComponent(name)}` : "";
		return `${this.session(id)}/files${path}?app=${encodeURIComponent(app)}`;
	}

	/** A file of the session's app `app`, or undefined when there is none. */
	async readFile(
		id: string,
		app: string,
		name: string,
	): Promise<string | undefined> {
		const response = await fetch(this.file(id, app, name));
		if (response.status === 404) return undefined;
		if (!response.ok) await decoded(response);
		return response.text();
	}

	async writeFile(
		id: string,
		app: string,
		name: string,
		content: string,
	): Promise<void> {
		const response = await fetch(this.file(id, app, name), {
			method: "PUT",
			headers: { "content-type": "text/plain; charset=utf-8" },
			body: content,
		});
		if (!response.ok) await decoded(response);
	}

	/** The files of the session's app `app`, by name. */
	async listFiles(id: string, app: string): Promise<Record<string, string>> {
		const body = await decoded<{ files: Record<string, string> }>(
			await fetch(this.file(id, app)),
		);
		return body.files;
	}

	/**
	 * Runs an app's host call on the backend: the field `key` of its answer,
	 * or a HostCallFailed naming the Python exception the handler sees.
	 */
	async hostCall(
		id: string,
		route: "fetch" | "complete",
		body: Record<string, string>,
		key: string,
	): Promise<string> {
		const response = await fetch(`${this.session(id)}/${route}`, {
			method: "POST",
			headers: { "content-type": "application/json" },
			body: JSON.stringify(body),
		});
		const answer = (await response.json().catch(() => ({}))) as Record<
			string,
			string
		>;
		if (response.ok) return answer[key];
		throw new HostCallFailed(
			answer.error ?? "OSError",
			answer.detail ?? `${response.status} ${response.statusText}`.trim(),
		);
	}

	async delete(id: string): Promise<void> {
		const response = await fetch(this.session(id), { method: "DELETE" });
		if (!response.ok) await decoded(response);
	}

	/**
	 * After a run whose end the page did not see, waits until the session no
	 * longer holds it, then says whether the server stored it. A run still held
	 * when the waiting runs out is pending: neither stored nor lost yet.
	 */
	async reconcile(
		id: string,
		runId: string,
	): Promise<{ session: Session; outcome: RunOutcome }> {
		let session = await this.get(id);
		for (
			let n = 0;
			session.in_flight_run_id === runId && n < this.wait.attempts;
			n++
		) {
			await new Promise((resolve) => setTimeout(resolve, this.wait.ms));
			session = await this.get(id);
		}
		const outcome: RunOutcome = session.runs.includes(runId)
			? "stored"
			: session.in_flight_run_id === runId
				? "pending"
				: "not-stored";
		return { session, outcome };
	}

	/** The session the chat opens with: the remembered one, else the newest, else a new one. */
	async start(remembered: string | null): Promise<Session> {
		const sessions = await this.list();
		const known = sessions.find((s) => s.id === remembered) ?? sessions[0];
		return this.get(known ? known.id : (await this.create()).id);
	}
}

const ACTIVE_KEY = "haiku.love.activeSession";

export function activeSession(): string | null {
	try {
		return localStorage.getItem(ACTIVE_KEY);
	} catch {
		return null;
	}
}

export function rememberSession(id: string): void {
	try {
		localStorage.setItem(ACTIVE_KEY, id);
	} catch {
		// A browser refusing storage opens the newest session next time.
	}
}
