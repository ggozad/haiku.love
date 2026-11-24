"use client";

import { HttpAgent } from "@ag-ui/client";
import type { Monty } from "@pydantic/monty/wasm";
import Link from "next/link";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { AppPane, useOpening } from "@/components/AppPane";
import { Alert } from "@/components/ui/alert";
import type { State } from "@/lib/app";
import {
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
import { LiveQueue } from "@/lib/live";
import { useMonty } from "@/lib/monty";
import { Composer } from "./Composer";
import { MessageList } from "./MessageList";
import { SessionMenu } from "./SessionMenu";

/**
 * Notes the data the user left the session's app at, unless the page already
 * holds the app's data: the page writes every change, so what it holds is at
 * least as new as any read.
 */
function remember(known: Map<string, State>, stored: Session) {
	const id = stored.state.app_id;
	if (typeof id === "string" && stored.live_data !== null && !known.has(id))
		known.set(id, stored.live_data);
}

function ChatSession({
	backend,
	pool,
	initial,
	onSessionChange,
}: {
	backend: Backend;
	pool: Monty | undefined;
	initial: Session;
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
	// Stop pressed while a message waits for the app's writes: it is not sent.
	const stopped = useRef(false);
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
				[],
				appId === undefined
					? undefined
					: { id: appId, data: known.current.get(appId) },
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

	const send = async (text: string) => {
		setNotice(null);
		setRunning(true);
		stopped.current = false;
		const saved = await Promise.all(
			[...queues.current.values()].map((q) => q.flush()),
		);
		if (stopped.current) {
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
		const outcome = await runTurn(agent, text, run.runId);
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
						stopped.current = true;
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
}: {
	base: string;
	wait?: { ms: number; attempts: number };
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
			onSessionChange={(id) => load(backend.get(id))}
		/>
	);
}
