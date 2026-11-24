"use client";

import { HttpAgent } from "@ag-ui/client";
import type { Monty } from "@pydantic/monty/wasm";
import Link from "next/link";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { AppPane, useOpening } from "@/components/AppPane";
import type { Driver } from "@/components/Preview";
import { Alert } from "@/components/ui/alert";
import type { State } from "@/lib/app";
import {
	type Answer,
	activeSession,
	Backend,
	rememberSession,
	type Session,
} from "@/lib/backend";
import {
	giveBack,
	loadDraft,
	loadPending,
	type PendingRun,
	runTurn,
	saveDraft,
	savePending,
	settlePending,
} from "@/lib/chat";
import { SessionHost } from "@/lib/host";
import { LiveQueue } from "@/lib/live";
import { useMonty } from "@/lib/monty";
import { failureText, type Step } from "@/lib/play";
import { Composer } from "./Composer";
import { MessageList } from "./MessageList";
import { SessionMenu } from "./SessionMenu";

/**
 * Notes the data the user left the session's app at, unless the page already
 * holds the app's data: the page writes every change, so what it holds is at
 * least as new as any read.
 */
/** Steps the agent takes in the app `app_id`, to answer by `deadline` (seconds since the epoch). */
interface AppSteps {
	command: string;
	app_id: string;
	steps: Step[];
	deadline: number;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function remember(known: Map<string, State>, stored: Session) {
	const id = stored.state.app_id;
	if (typeof id === "string" && stored.live_data !== null && !known.has(id))
		known.set(id, stored.live_data);
}

function ChatSession({
	backend,
	pool,
	initial,
	pause,
	onSessionChange,
}: {
	backend: Backend;
	pool: Monty | undefined;
	initial: Session;
	pause: number;
	onSessionChange: (id: string) => void;
}) {
	const sessionId = initial.id;
	const [title, setTitle] = useState(initial.title);
	const [agent] = useState(
		() =>
			new HttpAgent({
				url: backend.streamUrl,
				threadId: sessionId,
				initialMessages: initial.messages,
				initialState: initial.state,
			}),
	);
	const [, rerender] = useReducer((n: number) => n + 1, 0);
	const [running, setRunning] = useState(false);
	// A run whose outcome is not known yet holds the session until it settles.
	const [unsettled, setUnsettled] = useState(
		() => loadPending(sessionId) !== null,
	);
	const [draft, setDraft] = useState(() => loadDraft(sessionId));
	const [notice, setNotice] = useState<string | null>(null);
	// The box as last rendered, read when a message comes back.
	const box = useRef(draft);
	useEffect(() => {
		box.current = draft;
	});
	const opening = useOpening();

	useEffect(() => {
		const { unsubscribe } = agent.subscribe({
			onMessagesChanged: rerender,
			onStateChanged: rerender,
		});
		return () => {
			unsubscribe();
			agent.abortRun();
		};
	}, [agent]);

	// The latest data of each app this page has shown, by the app's id.
	const known = useRef(new Map<string, State>());
	// biome-ignore lint/correctness/useExhaustiveDependencies: the stored data counts once, on mount
	useEffect(() => remember(known.current, initial), []);
	// The message being sent: Stop aborts it, and the agent's steps with it.
	const sending = useRef<AbortController | null>(null);
	// Each shown app's driver, by the app's id.
	const drivers = useRef(new Map<string, Driver>());
	// Each app's writes to the session, by the app's id.
	const queues = useRef(new Map<string, LiveQueue>());
	const queue = (id: string) => {
		let found = queues.current.get(id);
		if (found === undefined) {
			found = new LiveQueue(
				(body) => backend.putLive(sessionId, id, body),
				(error) =>
					setNotice(
						`Your changes to the app could not be saved: ${error.message}`,
					),
			);
			queues.current.set(id, found);
		}
		return found;
	};

	// The pane follows the state's app. The same app again keeps the preview
	// and what the user did with it. Another app opens with the data the user
	// left it at, or its own initial data.
	const { app, app_id: appId } = agent.state as {
		app?: unknown;
		app_id?: string;
	};
	const shownKey = app === undefined ? "" : JSON.stringify([appId, app]);
	const shown = useRef<string | null>(null);
	// biome-ignore lint/correctness/useExhaustiveDependencies: the app's content decides
	useEffect(() => {
		if (pool === undefined || shownKey === shown.current) return;
		shown.current = shownKey;
		if (shownKey === "") opening.clear();
		else
			opening.open(
				pool,
				app,
				appId === undefined
					? undefined
					: { id: appId, data: known.current.get(appId) },
				appId === undefined
					? undefined
					: new SessionHost(backend, sessionId, appId),
			);
	}, [shownKey, pool]);

	const show = useCallback(
		(stored: Session) => {
			setTitle(stored.title);
			remember(known.current, stored);
			agent.setMessages(stored.messages);
			agent.setState(stored.state);
		},
		[agent],
	);

	const changeDraft = (text: string) => {
		setDraft(text);
		saveDraft(sessionId, text);
	};

	const restore = useCallback(
		(text: string, why: string) => {
			const back = giveBack(box.current, text);
			// Saved as well as set: a session switch unmounts this one, and the
			// message waits in that session's draft.
			saveDraft(sessionId, back);
			setDraft(back);
			setNotice(`${why} Your message is back in the box.`);
		},
		[sessionId],
	);

	// Settles a run whose end the page did not see: the message comes back
	// only when the server did not store the turn.
	const settle = useCallback(
		async (
			run: PendingRun,
			failure: string | null,
			current: () => boolean = () => true,
		) => {
			try {
				const { session, outcome } = await backend.reconcile(
					sessionId,
					run.runId,
				);
				if (!current()) return;
				show(session);
				if (outcome === "pending") {
					setNotice(
						"The reply is still being saved. Reload the page in a moment to see it.",
					);
					return;
				}
				settlePending(sessionId, run.runId);
				if (outcome === "stored") {
					setNotice("The connection dropped, but the reply was saved.");
				} else {
					restore(
						run.text,
						failure === null
							? "The reply was stopped."
							: `The reply failed: ${failure}`,
					);
				}
			} catch (error) {
				if (!current()) return;
				setNotice(
					`Whether the reply was saved is not known yet: ${(error as Error).message}. Reload the page to check.`,
				);
			}
		},
		[backend, sessionId, show, restore],
	);

	// A run a previous page started and never settled.
	useEffect(() => {
		const run = loadPending(sessionId);
		if (!run) return;
		let current = true;
		setNotice("Checking whether the last reply was saved.");
		settle(run, null, () => current).finally(() => {
			if (current) setUnsettled(loadPending(sessionId) !== null);
		});
		return () => {
			current = false;
		};
	}, [sessionId, settle]);

	const answer = async (command: string, body: Answer) => {
		try {
			await backend.answerSteps(sessionId, command, body);
		} catch (error) {
			setNotice(
				`The agent's steps could not be reported: ${(error as Error).message}`,
			);
		}
	};

	// Takes the agent's steps on the app, once its preview shows, and answers with what the app did.
	const takeSteps = async (asked: AppSteps, signal: AbortSignal) => {
		const shown = (agent.state as { app_id?: string }).app_id;
		if (shown !== asked.app_id) {
			await answer(asked.command, {
				states: [],
				failure: "another app is on screen",
			});
			return;
		}
		const late = () => Date.now() >= asked.deadline * 1000;
		let driver = drivers.current.get(asked.app_id);
		// ponytail: polls for the preview, which opens once the app validates.
		while (driver === undefined) {
			if (signal.aborted) return;
			if (late()) {
				await answer(asked.command, { states: [], failure: "ran out of time" });
				return;
			}
			await sleep(50);
			driver = drivers.current.get(asked.app_id);
		}
		const played = await driver(asked.steps, async () => {
			await sleep(pause);
			return !signal.aborted && !late();
		});
		if (signal.aborted) return;
		const failure = played.failure
			? failureText(played.failure)
			: played.states.length < asked.steps.length
				? "ran out of time"
				: undefined;
		await answer(asked.command, {
			start: played.start,
			states: played.states,
			...(failure && { failure }),
		});
	};

	const send = async (text: string) => {
		setNotice(null);
		setRunning(true);
		const sent = new AbortController();
		sending.current = sent;
		const saved = await Promise.all(
			[...queues.current.values()].map((q) => q.flush()),
		);
		if (sent.signal.aborted) {
			setRunning(false);
			return;
		}
		if (saved.includes(false)) {
			setNotice(
				"Your changes to the app could not be saved, so the message was not sent. Try again.",
			);
			setRunning(false);
			return;
		}
		changeDraft("");
		const run = { runId: crypto.randomUUID(), text };
		savePending(sessionId, run);
		const outcome = await runTurn(agent, text, run.runId, (name, value) => {
			if (name === "app_steps") void takeSteps(value as AppSteps, sent.signal);
		});
		sent.abort();
		if (outcome.finished) {
			settlePending(sessionId, run.runId);
			try {
				show(await backend.get(sessionId));
			} catch (error) {
				setNotice(
					`The reply was saved, but the session could not be reloaded: ${(error as Error).message}`,
				);
			}
		} else {
			await settle(run, outcome.failure);
			setUnsettled(loadPending(sessionId) !== null);
		}
		setRunning(false);
	};

	return (
		<div className="grid h-full grid-cols-[minmax(22rem,2fr)_3fr]">
			<section className="flex min-h-0 flex-col border-r">
				<header className="flex items-center gap-2 border-b px-4 py-2">
					<SessionMenu
						backend={backend}
						sessionId={sessionId}
						title={title}
						hasApp={app !== undefined}
						running={running}
						onSessionChange={onSessionChange}
						onRenamed={setTitle}
						onError={setNotice}
					/>
					<Link
						className="ml-auto text-sm text-muted-foreground underline"
						href="/preview"
					>
						Preview an app
					</Link>
				</header>
				<MessageList messages={agent.messages} running={running} />
				{notice && (
					<div className="mx-auto w-full max-w-2xl px-4 pb-2">
						<Alert>{notice}</Alert>
					</div>
				)}
				<Composer
					draft={draft}
					onDraftChange={changeDraft}
					onSend={send}
					onStop={() => {
						sending.current?.abort();
						agent.abortRun();
					}}
					running={running}
					blocked={unsettled}
				/>
			</section>
			<section className="min-h-0 overflow-y-auto p-4">
				{pool === undefined ? (
					<p className="text-sm text-muted-foreground">Starting the sandbox…</p>
				) : (
					<AppPane
						opening={opening}
						pool={pool}
						folded
						onChange={(id, data) => {
							known.current.set(id, data);
							queue(id).change(data);
						}}
						onPress={(id, action, context) => queue(id).press(action, context)}
						onDriver={(id, driver) =>
							driver
								? drivers.current.set(id, driver)
								: drivers.current.delete(id)
						}
					/>
				)}
			</section>
		</div>
	);
}

/** The chat with the builder at `base`, in the session this browser had open. */
export function ChatPage({
	base,
	wait,
	pause = 400,
}: {
	base: string;
	wait?: { ms: number; attempts: number };
	/** The pause before each of the agent's steps in the app, in milliseconds. */
	pause?: number;
}) {
	const [backend] = useState(() => new Backend(base, wait));
	const pool = useMonty();
	const [session, setSession] = useState<Session | null>(null);
	const [error, setError] = useState<string | null>(null);

	// Only the latest load lands: a later choice of session cancels an earlier one.
	const cancel = useRef(() => {});
	const load = useCallback((loading: Promise<Session>) => {
		cancel.current();
		let current = true;
		loading
			.then((stored) => {
				if (!current) return;
				rememberSession(stored.id);
				setSession(stored);
			})
			.catch((err: Error) => current && setError(err.message));
		cancel.current = () => {
			current = false;
		};
		return cancel.current;
	}, []);

	useEffect(() => {
		load(backend.start(activeSession()));
		return () => cancel.current();
	}, [backend, load]);

	if (error) return <Alert>The sessions could not be loaded: {error}</Alert>;
	if (!session) return <p className="p-4 text-sm">Loading…</p>;
	return (
		<ChatSession
			key={session.id}
			backend={backend}
			pool={pool}
			initial={session}
			pause={pause}
			onSessionChange={(id) => load(backend.get(id))}
		/>
	);
}
