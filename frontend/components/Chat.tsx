"use client";

import { HttpAgent } from "@ag-ui/client";
import { useEffect, useState } from "react";
import { useMonty } from "@/lib/monty";
import { AppPane, useOpening } from "./AppPane";

interface Entry {
	id: string;
	from: "user" | "builder";
	text: string;
}

/** A chat with the builder at `url`, and the preview of the app it built last. */
export function Chat({ url }: { url: string }) {
	const pool = useMonty();
	const [agent] = useState(() => new HttpAgent({ url }));
	const [entries, setEntries] = useState<Entry[]>([]);
	const [draft, setDraft] = useState("");
	const [running, setRunning] = useState(false);
	const opening = useOpening();

	useEffect(() => () => agent.abortRun(), [agent]);

	if (pool === undefined) return <p>Starting the sandbox…</p>;
	const sandbox = pool;

	function say(from: Entry["from"], text: string) {
		setEntries((all) => [...all, { id: crypto.randomUUID(), from, text }]);
	}

	async function send() {
		const text = draft.trim();
		setDraft("");
		say("user", text);
		agent.addMessage({ id: crypto.randomUUID(), role: "user", content: text });
		setRunning(true);
		try {
			await agent.runAgent(
				{},
				{
					onTextMessageEndEvent({ textMessageBuffer }) {
						say("builder", textMessageBuffer);
					},
					onStateSnapshotEvent({ event }) {
						say("builder", "Built the app.");
						opening.open(sandbox, event.snapshot.app, []);
					},
					onRunErrorEvent({ event }) {
						say("builder", event.message);
					},
				},
			);
		} catch (error) {
			say("builder", (error as Error).message);
		} finally {
			setRunning(false);
		}
	}

	return (
		<div className="grid grid-cols-[24rem_1fr] gap-6">
			<section className="space-y-3 text-sm">
				<ul aria-label="Messages" className="space-y-2">
					{entries.map((entry) => (
						<li
							key={entry.id}
							className={
								entry.from === "user"
									? "rounded bg-neutral-100 p-2"
									: "whitespace-pre-wrap p-2"
							}
						>
							{entry.text}
						</li>
					))}
				</ul>
				{running && <p className="text-neutral-600">Building the app…</p>}
				<label className="block font-semibold" htmlFor="message">
					Message
				</label>
				<textarea
					id="message"
					className="h-24 w-full rounded border p-2"
					value={draft}
					onChange={(event) => setDraft(event.target.value)}
				/>
				<button
					type="button"
					className="rounded border px-3 py-1"
					disabled={running || draft.trim() === ""}
					onClick={send}
				>
					Send
				</button>
			</section>
			<AppPane opening={opening} pool={pool} />
		</div>
	);
}
