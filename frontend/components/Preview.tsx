"use client";

import { renderMarkdown } from "@a2ui/markdown-it";
import { A2uiSurface, MarkdownContext } from "@a2ui/react";
import type { ActionPayload, SurfaceModel } from "@a2ui/web_core";
import type { Monty } from "@pydantic/monty/wasm";
import { useEffect, useRef, useState } from "react";
import {
	type App,
	fileName,
	MAX_FILE_BYTES,
	message,
	operations,
	processor,
	type State,
	SURFACE_ID,
} from "@/lib/app";
import { FixtureHost, granted, type Host } from "@/lib/host";
import { drive, type Played, type Step } from "@/lib/play";
import {
	act,
	start as begin,
	HandlerFailed,
	HOST_LIMITS,
	type HostLimits,
	within,
} from "@/lib/runtime";
import { type Files, FilesContext, RENDERED } from "./files";

const ignore = () => {};

/** A host call's failure, shown as `what`'s. */
function callFailed(what: string, error: unknown): HandlerFailed {
	const { name, message } = error as Error;
	return new HandlerFailed(what, "raised", `${name}: ${message}`);
}

/**
 * Takes steps on the preview, in turn with the user's presses, and gives the
 * data it started from and the data after each step. `before` runs before
 * each step, and the steps stop once it returns false.
 */
export type Driver = (
	steps: Step[],
	before: () => Promise<boolean>,
) => Promise<Played>;

interface Props {
	app: App;
	pool: Monty;
	/** Where the handlers' host calls go, as the app's grants allow: a host with no fixture when left out. */
	host?: Host;
	/** Fold the data model and Reset under a closed "Data" toggle. */
	folded?: boolean;
	/** The data the user left the app at: the preview resumes from it and runs no start hook. */
	start?: State;
	/** Each change of the data model. */
	onChange?: (data: State) => void;
	/** Each press of the user's, with its context, once its handler has run or failed. */
	onPress?: (action: string, context: State) => void;
	/** The preview's driver once it renders, and undefined once it goes. */
	onDriver?: (driver: Driver | undefined) => void;
	/** How long each host call may take, and a handler in all. */
	limits?: HostLimits;
}

/** An app's surface with its handlers on Monty, its data model and its last handler failure. */
export function Preview({
	app,
	pool,
	host,
	folded = false,
	start,
	onChange,
	onPress,
	onDriver,
	limits = HOST_LIMITS,
}: Props) {
	// The actions a driven surface sends, while a driver takes steps.
	const sent = useRef<ActionPayload[] | null>(null);
	const [rendering] = useState(() => {
		const created = processor((action) => {
			if (sent.current) sent.current.push(action);
			else return run(action);
		}, RENDERED);
		created.processMessages(operations({ ...app, data: start ?? app.data }));
		return created;
	});
	const surface = rendering.model.getSurface(SURFACE_ID) as SurfaceModel;
	const [state, setState] = useState<State>(start ?? app.data);
	// The latest callbacks, read when the data model changes or a press lands.
	const report = useRef({ onChange, onPress, onDriver });
	useEffect(() => {
		report.current = { onChange, onPress, onDriver };
	});
	const [failure, setFailure] = useState<HandlerFailed>();
	const [busy, setBusy] = useState(false);
	const [driving, setDriving] = useState(false);
	// The user's presses and the driver's steps, one at a time, in order.
	const turns = useRef(Promise.resolve());
	const inTurn = <T,>(task: () => Promise<T>): Promise<T> => {
		const done = turns.current.then(task);
		turns.current = done.then(ignore, ignore);
		return done;
	};
	// A result from an earlier generation, before a reset or unmount, is dropped.
	const generation = useRef(0);
	const [source] = useState(() => host ?? new FixtureHost({}));
	const [hosted] = useState(() => granted(app, source));
	// The app's files, for an app granted them: its starting files under the written ones.
	const [files, setFiles] = useState<Record<string, string>>();
	const showFiles = () => {
		if (!app.grants?.files) return;
		source
			.list()
			.then((written) => setFiles({ ...app.files, ...written }), ignore);
	};
	// Aborts the handler running, at a reset or unmount.
	const stopping = useRef(new AbortController());

	// biome-ignore lint/correctness/useExhaustiveDependencies: the app and its host are fixed for the preview's life
	useEffect(() => {
		stopping.current = new AbortController();
		const subscription = surface.dataModel.subscribe("/", () => {
			const now = structuredClone(surface.dataModel.get("/"));
			setState(now);
			report.current.onChange?.(now);
		});
		if (start === undefined) starting();
		else showFiles();
		return () => {
			subscription.unsubscribe();
			generation.current += 1;
			stopping.current.abort();
		};
	}, [surface]);

	const handled = (action: ActionPayload, signal = stopping.current.signal) =>
		act(
			pool,
			app,
			structuredClone(surface.dataModel.get("/")),
			action.name,
			action.context as State,
			hosted,
			{ signal, limits },
		);

	const update = (value: State) =>
		rendering.processMessages([
			message("updateDataModel", { path: "/", value }),
		]);

	/**
	 * Runs `task` in turn into the data. A reset or unmount after it is
	 * scheduled drops it, whether it has started or not.
	 */
	function inGeneration(
		task: (signal: AbortSignal) => Promise<State | HandlerFailed>,
		done: () => void = ignore,
	) {
		const current = generation.current;
		const { signal } = stopping.current;
		setBusy(true);
		return inTurn(async () => {
			if (current !== generation.current) return;
			const result = await task(signal);
			if (current !== generation.current) return;
			settle(result, done);
		});
	}

	/** Takes a handler's result into the data, or shows its failure. */
	function settle(result: State | HandlerFailed, done: () => void = ignore) {
		done();
		if (result instanceof HandlerFailed) setFailure(result);
		else update(result);
		showFiles();
		setBusy(false);
	}

	/** The host call within its limit, stopped by a reset or unmount. */
	function bounded<T>(
		name: "read_file" | "write_file",
		call: Promise<T>,
		signal: AbortSignal,
	) {
		const seconds = limits.calls[name];
		return within(
			call,
			seconds,
			`${name} took longer than ${seconds} s`,
			signal,
		);
	}

	/** Stores an uploaded file: the failure, if any. */
	async function store(
		name: string,
		content: string,
		signal = stopping.current.signal,
	) {
		try {
			await bounded(
				"write_file",
				hosted.write_file([name, content], {}),
				signal,
			);
		} catch (error) {
			return callFailed("upload", error);
		}
		showFiles();
	}

	const fileActions: Files = {
		async upload(file, send) {
			const current = generation.current;
			const { signal } = stopping.current;
			if (file.size > MAX_FILE_BYTES) {
				setFailure(
					new HandlerFailed(
						"upload",
						"raised",
						`'${file.name}' is over ${MAX_FILE_BYTES} bytes`,
					),
				);
				return;
			}
			let content: string;
			try {
				content = new TextDecoder("utf-8", { fatal: true }).decode(
					await file.arrayBuffer(),
				);
			} catch {
				setFailure(
					new HandlerFailed(
						"upload",
						"raised",
						`'${file.name}' is not UTF-8 text`,
					),
				);
				return;
			}
			const name = fileName(file.name);
			setBusy(true);
			// The write, the name and the action's handler take one turn, so no driver comes between.
			await inTurn(async () => {
				if (current !== generation.current) return;
				const failure = await store(name, content, signal);
				if (current !== generation.current) return;
				if (failure !== undefined) {
					settle(failure);
					return;
				}
				const captured: ActionPayload[] = [];
				sent.current = captured;
				try {
					await send(name);
				} finally {
					sent.current = null;
				}
				const [action] = captured;
				const result = await handled(action, signal);
				if (current !== generation.current) return;
				settle(result, () =>
					report.current.onPress?.(action.name, action.context as State),
				);
			});
		},
		async download(name) {
			const current = generation.current;
			const { signal } = stopping.current;
			let content: unknown;
			try {
				content = await bounded(
					"read_file",
					hosted.read_file([name], {}),
					signal,
				);
			} catch (error) {
				if (current === generation.current) {
					setFailure(callFailed("download", error));
				}
				return;
			}
			const url = URL.createObjectURL(
				new Blob([String(content)], { type: "text/plain;charset=utf-8" }),
			);
			const link = document.createElement("a");
			link.href = url;
			link.download = name;
			link.click();
			URL.revokeObjectURL(url);
		},
	};

	/** Runs the app's start hook into the data, if it has one. */
	function starting() {
		if (app.hooks?.start === undefined) showFiles();
		else inGeneration((signal) => begin(pool, app, hosted, { signal, limits }));
	}

	function run(action: ActionPayload) {
		return inGeneration(
			(signal) => handled(action, signal),
			() => report.current.onPress?.(action.name, action.context as State),
		);
	}

	// biome-ignore lint/correctness/useExhaustiveDependencies: one driver per preview
	useEffect(() => {
		const driver: Driver = (steps, before) =>
			inTurn(async () => {
				setBusy(true);
				setDriving(true);
				sent.current = [];
				try {
					const played = await drive(
						app,
						steps,
						{
							surface,
							sent: sent.current,
							store,
							async run(action) {
								const result = await handled(action);
								showFiles();
								if (result instanceof HandlerFailed) {
									setFailure(result);
									return result;
								}
								update(result);
							},
						},
						before,
					);
					return played;
				} finally {
					sent.current = null;
					setBusy(false);
					setDriving(false);
				}
			});
		report.current.onDriver?.(driver);
		return () => report.current.onDriver?.(undefined);
	}, [surface]);

	function reset() {
		generation.current += 1;
		stopping.current.abort();
		stopping.current = new AbortController();
		rendering.processMessages([
			message("updateDataModel", {
				path: "/",
				value: structuredClone(app.data),
			}),
		]);
		setFailure(undefined);
		setBusy(false);
		starting();
	}

	const screen = (
		<>
			<div data-testid="surface" inert={busy}>
				<MarkdownContext.Provider value={renderMarkdown}>
					<FilesContext.Provider value={fileActions}>
						<A2uiSurface surface={surface as never} />
					</FilesContext.Provider>
				</MarkdownContext.Provider>
			</div>
		</>
	);
	const data = (
		<>
			<button
				type="button"
				className="rounded border px-3 py-1"
				disabled={driving}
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
			{files && (
				<pre
					data-testid="files"
					className="overflow-auto rounded bg-neutral-100 p-3 text-xs"
				>
					{Object.entries(files)
						.map(([name, text]) => `${name}\n${text}`)
						.join("\n\n") || "No files yet."}
				</pre>
			)}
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
