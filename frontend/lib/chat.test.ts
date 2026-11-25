import type { Message } from "@ag-ui/client";
import { describe, expect, test } from "vitest";
import {
	activitySummary,
	callDescription,
	giveBack,
	runTurn,
	type Step,
	segments,
	type TurnAgent,
	textOf,
	toolResults,
} from "./chat";

const call = (
	id: string,
	args = '{"request": "A counter."}',
	name = "change_app",
) => ({
	id,
	type: "function" as const,
	function: { name, arguments: args },
});
const STEPS =
	'{"steps": [{"fill": "/draft", "value": "milk"}, {"press": "add"}]}';

const CONVERSATION: Message[] = [
	{ id: "u1", role: "user", content: "A counter." },
	{ id: "r1", role: "reasoning", content: "Thinking." },
	{ id: "a1", role: "assistant", toolCalls: [call("c1")] },
	{
		id: "t1",
		role: "tool",
		toolCallId: "c1",
		content: "The app is on screen.",
	},
	{ id: "a2", role: "assistant", content: "Here it is." },
	{ id: "u2", role: "user", content: [{ type: "text", text: "Thanks." }] },
];

describe("segments", () => {
	test("folds each stretch of reasoning and calls into one activity", () => {
		const parts = segments(CONVERSATION);

		expect(parts.map((p) => p.kind)).toEqual([
			"message",
			"activity",
			"message",
			"message",
		]);
		expect(parts[1]).toMatchObject({
			key: "r1",
			steps: [{ kind: "reasoning", content: "Thinking." }, { kind: "call" }],
		});
	});

	test("reads each call's result and each message's text", () => {
		expect(toolResults(CONVERSATION).get("c1")).toBe("The app is on screen.");
		expect(textOf(CONVERSATION[5])).toBe("");
	});
});

describe("activitySummary", () => {
	const reasoning: Step = { kind: "reasoning", id: "r", content: "" };
	const build: Step = { kind: "call", call: call("c1") };
	const use: Step = { kind: "call", call: call("t1", STEPS, "use_app") };

	test.each([
		[[reasoning], "Reasoning"],
		[[reasoning, build], "Changed the app"],
		[[build, build], "2 changes"],
		[[use], "Used the app"],
		[[use, use], "Used the app twice"],
		[[use, use, use], "Used the app 3 times"],
		[[build, use], "Changed the app, used it"],
		[[build, build, use, use], "2 changes, used it twice"],
	])("summarises %#", (steps, summary) => {
		expect(activitySummary(steps as Step[])).toBe(summary);
	});
});

describe("callDescription", () => {
	test("is the request the call made", () => {
		expect(callDescription(call("c1"))).toBe("A counter.");
	});

	test("is the steps a use took", () => {
		expect(callDescription(call("t1", STEPS, "use_app"))).toBe(
			'Fill /draft with "milk", press add',
		);
	});

	test("names an upload's file and where its name goes", () => {
		const steps = JSON.stringify({
			steps: [{ upload: "/file", name: "notes.txt", content: "x" }],
		});

		expect(callDescription(call("t1", steps, "use_app"))).toBe(
			"Upload notes.txt to /file",
		);
	});

	test("is the raw arguments while they still stream", () => {
		expect(callDescription(call("c1", '{"requ'))).toBe('{"requ');
	});
});

test("gives a message back ahead of the draft", () => {
	expect(giveBack("And blue.", "A counter.")).toBe("A counter.\n\nAnd blue.");
	expect(giveBack("  ", "A counter.")).toBe("A counter.");
});

function agent(run: TurnAgent["runAgent"]): TurnAgent & { log: Message[][] } {
	const self = {
		messages: [] as Message[],
		state: { app: 1 } as unknown,
		log: [] as Message[][],
		addMessage(message: Message) {
			self.messages = [...self.messages, message];
			self.state = { app: 2 };
		},
		setMessages(messages: Message[]) {
			self.messages = messages;
			self.log.push(messages);
		},
		setState(state: Record<string, unknown>) {
			self.state = state;
		},
		runAgent: run,
	};
	return self;
}

const ignore = () => {};

describe("runTurn", () => {
	test("hands each custom event on", async () => {
		const got: [string, unknown][] = [];
		const a = agent(async (_, s) => {
			s.onCustomEvent({ event: { name: "app_steps", value: { n: 1 } } });
			s.onRunFinishedEvent();
		});

		await runTurn(a, "Hi.", "r1", (name, value) => got.push([name, value]));

		expect(got).toEqual([["app_steps", { n: 1 }]]);
	});

	test("keeps a finished run", async () => {
		const a = agent(async (_, s) => s.onRunFinishedEvent());

		expect(await runTurn(a, "Hi.", "r1", ignore)).toEqual({ finished: true });
		expect(a.messages).toHaveLength(1);
	});

	test("undoes a run that failed", async () => {
		const a = agent(async (_, s) =>
			s.onRunErrorEvent({ event: { message: "lost" } }),
		);

		expect(await runTurn(a, "Hi.", "r1", ignore)).toEqual({
			finished: false,
			failure: "lost",
		});
		expect(a.messages).toEqual([]);
		expect(a.state).toEqual({ app: 1 });
	});

	test("undoes a stopped run without a failure", async () => {
		const a = agent(async (_, s) =>
			s.onRunErrorEvent({ event: { message: "aborted", code: "abort" } }),
		);

		expect(await runTurn(a, "Hi.", "r1", ignore)).toEqual({
			finished: false,
			failure: null,
		});
	});

	test("undoes a run whose request failed", async () => {
		const a = agent(async () => {
			throw new Error("HTTP 500");
		});
		a.state = undefined;

		expect(await runTurn(a, "Hi.", "r1", ignore)).toEqual({
			finished: false,
			failure: "HTTP 500",
		});
		expect(a.state).toEqual({});
	});
});
