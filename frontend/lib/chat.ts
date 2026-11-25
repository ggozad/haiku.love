import type { Message, ToolCall } from "@ag-ui/client";

export type Step =
	| { kind: "reasoning"; id: string; content: string }
	| { kind: "call"; call: ToolCall };

export type Segment =
	| { kind: "message"; message: Message }
	| { kind: "activity"; key: string; steps: Step[] };

/** Tool results by the id of the call they answer. */
export function toolResults(messages: Message[]): Map<string, string> {
	const results = new Map<string, string>();
	for (const message of messages) {
		if (message.role === "tool")
			results.set(message.toolCallId, textOf(message));
	}
	return results;
}

// The conversation as it reads: each unbroken stretch of reasoning and tool
// calls becomes one activity, placed where its first step was.
export function segments(messages: Message[]): Segment[] {
	const out: Segment[] = [];
	let activity: Extract<Segment, { kind: "activity" }> | null = null;
	const step = (key: string, next: Step) => {
		if (!activity) {
			activity = { kind: "activity", key, steps: [] };
			out.push(activity);
		}
		activity.steps.push(next);
	};
	for (const message of messages) {
		if (message.role === "reasoning") {
			step(message.id, {
				kind: "reasoning",
				id: message.id,
				content: message.content,
			});
		} else if (message.role === "assistant") {
			for (const call of message.toolCalls ?? [])
				step(call.id, { kind: "call", call });
			if (message.content) {
				activity = null;
				out.push({ kind: "message", message });
			}
		} else if (message.role !== "tool") {
			activity = null;
			out.push({ kind: "message", message });
		}
	}
	return out;
}

/** One line for an activity: the changes it made to the app and its uses of it. */
export function activitySummary(steps: Step[]): string {
	const count = (name: string) =>
		steps.filter((s) => s.kind === "call" && s.call.function.name === name)
			.length;
	const changes = count("change_app");
	const uses = count("use_app");
	const changed =
		changes === 0
			? ""
			: changes === 1
				? "Changed the app"
				: `${changes} changes`;
	if (uses === 0) return changed || "Reasoning";
	const times = uses === 1 ? "" : uses === 2 ? " twice" : ` ${uses} times`;
	return changed ? `${changed}, used it${times}` : `Used the app${times}`;
}

type AppStep =
	| { fill: string; value: unknown }
	| { press: string }
	| { upload: string; name: string };

/** What a call asked for: a change's request, a use's steps, or the raw arguments while they still stream. */
export function callDescription(call: ToolCall): string {
	try {
		const args = JSON.parse(call.function.arguments);
		if (call.function.name !== "use_app") return String(args.request);
		const steps = (args.steps as AppStep[]).map((step) =>
			"press" in step
				? `press ${step.press}`
				: "upload" in step
					? `upload ${step.name} to ${step.upload}`
					: `fill ${step.fill} with ${JSON.stringify(step.value)}`,
		);
		const text = steps.join(", ");
		return text.charAt(0).toUpperCase() + text.slice(1);
	} catch {
		return call.function.arguments;
	}
}

export function textOf(message: Message): string {
	return typeof message.content === "string" ? message.content : "";
}

// What a turn needs from the agent running it.
export interface TurnAgent {
	messages: Message[];
	state: unknown;
	addMessage(message: Message): void;
	setMessages(messages: Message[]): void;
	setState(state: Record<string, unknown>): void;
	runAgent(
		parameters: { runId: string },
		subscriber: {
			onRunFinishedEvent: () => void;
			onCustomEvent: (params: {
				event: { name: string; value: unknown };
			}) => void;
			onRunErrorEvent: (params: {
				event: { message: string; code?: string };
			}) => void;
		},
	): Promise<unknown>;
}

export type TurnOutcome =
	| { finished: true }
	| { finished: false; failure: string | null };

/**
 * Runs one message. A run is kept only when it finished: a stopped or failed
 * run is undone to the messages and state from before it.
 */
export async function runTurn(
	agent: TurnAgent,
	text: string,
	runId: string,
	onCustom: (name: string, value: unknown) => void,
): Promise<TurnOutcome> {
	const saved = {
		messages: structuredClone(agent.messages),
		state: structuredClone(agent.state ?? {}) as Record<string, unknown>,
	};
	agent.addMessage({ id: crypto.randomUUID(), role: "user", content: text });
	let finished = false;
	let failure: string | null = null;
	try {
		await agent.runAgent(
			{ runId },
			{
				onRunFinishedEvent: () => {
					finished = true;
				},
				onCustomEvent: ({ event }) => onCustom(event.name, event.value),
				onRunErrorEvent: ({ event }) => {
					// The client reports a stopped run as an error coded "abort".
					if (event.code !== "abort") failure = event.message;
				},
			},
		);
	} catch (error) {
		failure ??= (error as Error).message;
	}
	if (finished && failure === null) return { finished: true };
	agent.setMessages(saved.messages);
	agent.setState(saved.state);
	return { finished: false, failure };
}

const DRAFT_KEY = "haiku.love.draft.";
const PENDING_KEY = "haiku.love.pending.";

export function loadDraft(sessionId: string): string {
	try {
		return sessionStorage.getItem(DRAFT_KEY + sessionId) ?? "";
	} catch {
		return "";
	}
}

export function saveDraft(sessionId: string, text: string): void {
	try {
		if (text) sessionStorage.setItem(DRAFT_KEY + sessionId, text);
		else sessionStorage.removeItem(DRAFT_KEY + sessionId);
	} catch {
		// A browser refusing storage keeps the draft in the page only.
	}
}

/** The box once a message comes back: the message, then any draft started meanwhile. */
export function giveBack(box: string, message: string): string {
	return [message, box].filter((text) => text.trim()).join("\n\n");
}

// A run the page started and has not settled, kept so a reload can still ask
// the server whether it was stored and give the message back.
export interface PendingRun {
	runId: string;
	text: string;
}

export function savePending(sessionId: string, run: PendingRun): void {
	try {
		sessionStorage.setItem(PENDING_KEY + sessionId, JSON.stringify(run));
	} catch {
		// A browser refusing storage settles the run in this page only.
	}
}

/** Forgets the run only while it is still the session's pending one. */
export function settlePending(sessionId: string, runId: string): void {
	try {
		if (loadPending(sessionId)?.runId === runId)
			sessionStorage.removeItem(PENDING_KEY + sessionId);
	} catch {
		// A browser refusing storage settles the run in this page only.
	}
}

export function loadPending(sessionId: string): PendingRun | null {
	try {
		const raw = sessionStorage.getItem(PENDING_KEY + sessionId);
		return raw ? (JSON.parse(raw) as PendingRun) : null;
	} catch {
		return null;
	}
}
