"use client";

import { renderMarkdown } from "@a2ui/markdown-it";
import { A2uiSurface, MarkdownContext } from "@a2ui/react";
import type { ActionPayload, SurfaceModel } from "@a2ui/web_core";
import type { Monty } from "@pydantic/monty/wasm";
import { useEffect, useRef, useState } from "react";
import {
	type App,
	message,
	operations,
	processor,
	type State,
	SURFACE_ID,
} from "@/lib/app";
import { act, HandlerFailed } from "@/lib/runtime";

interface Props {
	app: App;
	/** The app's grants, or null when they are not known. */
	grants: string[] | null;
	pool: Monty;
	/** Fold the data model and Reset under a closed "Data" toggle. */
	folded?: boolean;
	/** The data to start from, when not the app's initial data. */
	start?: State;
	/** Each change of the data model. */
	onChange?: (data: State) => void;
	/** Each press, with its context, once its handler has run or failed. */
	onPress?: (action: string, context: State) => void;
}

/** An app's surface with its handlers on Monty, its data model and its last handler failure. */
export function Preview({
	app,
	grants,
	pool,
	folded = false,
	start,
	onChange,
	onPress,
}: Props) {
	const [rendering] = useState(() => {
		const created = processor((action) => run(action));
		created.processMessages(operations({ ...app, data: start ?? app.data }));
		return created;
	});
	const surface = rendering.model.getSurface(SURFACE_ID) as SurfaceModel;
	const [state, setState] = useState<State>(start ?? app.data);
	// The latest callbacks, read when the data model changes or a press lands.
	const report = useRef({ onChange, onPress });
	useEffect(() => {
		report.current = { onChange, onPress };
	});
	const [failure, setFailure] = useState<HandlerFailed>();
	const [busy, setBusy] = useState(false);
	// A result from an earlier generation, before a reset or unmount, is dropped.
	const generation = useRef(0);

	useEffect(() => {
		const subscription = surface.dataModel.subscribe("/", () => {
			const now = structuredClone(surface.dataModel.get("/"));
			setState(now);
			report.current.onChange?.(now);
		});
		return () => {
			subscription.unsubscribe();
			generation.current += 1;
		};
	}, [surface]);

	async function run(action: ActionPayload) {
		const current = generation.current;
		setBusy(true);
		const result = await act(
			pool,
			app,
			structuredClone(surface.dataModel.get("/")),
			action.name,
			action.context as State,
		);
		if (current !== generation.current) return;
		report.current.onPress?.(action.name, action.context as State);
		if (result instanceof HandlerFailed) {
			setFailure(result);
		} else {
			rendering.processMessages([
				message("updateDataModel", { path: "/", value: result }),
			]);
		}
		setBusy(false);
	}

	function reset() {
		generation.current += 1;
		rendering.processMessages([
			message("updateDataModel", {
				path: "/",
				value: structuredClone(app.data),
			}),
		]);
		setFailure(undefined);
		setBusy(false);
	}

	const missing = grants === null ? [] : grants;
	const screen = (
		<>
			{grants === null && (
				<p className="text-sm text-amber-700">
					The preview has no host functions.
				</p>
			)}
			{missing.length > 0 && (
				<p className="text-sm text-amber-700">
					The preview has no host functions: {missing.join(", ")}.
				</p>
			)}
			<div data-testid="surface" inert={busy}>
				<MarkdownContext.Provider value={renderMarkdown}>
					<A2uiSurface surface={surface as never} />
				</MarkdownContext.Provider>
			</div>
		</>
	);
	const data = (
		<>
			<button
				type="button"
				className="rounded border px-3 py-1"
				onClick={reset}
			>
				Reset
			</button>
			<pre
				data-testid="state"
				className="overflow-auto rounded bg-neutral-100 p-3 text-xs"
			>
				{JSON.stringify(state, null, 2)}
			</pre>
		</>
	);
	const failed = failure && (
		<p className="whitespace-pre-wrap text-sm text-red-700">
			{failure.handler}: {failure.message}
		</p>
	);
	if (folded) {
		return (
			<div className="space-y-3">
				{screen}
				{failed}
				<details className="space-y-2 text-sm">
					<summary className="cursor-pointer text-muted-foreground">
						Data
					</summary>
					<div className="space-y-2 pt-2">{data}</div>
				</details>
			</div>
		);
	}
	return (
		<div className="grid grid-cols-[1fr_20rem] gap-6">
			<div className="space-y-3">{screen}</div>
			<div className="space-y-3">
				{data}
				{failed}
			</div>
		</div>
	);
}
