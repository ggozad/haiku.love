import {
	FunctionSnapshot,
	type Monty,
	MontyComplete,
	MontyError,
	NameLookupSnapshot,
	type Snapshot,
} from "@pydantic/monty/wasm";
import { type App, describe, LIMITS, type State } from "./app";
import {
	type Bound,
	type Calls,
	type FileCalls,
	HostError,
	type HostName,
	onAPath,
	PARAMETERS,
} from "./host";

/** How long each host call may take, and a handler in all, in seconds. */
export interface HostLimits {
	calls: Record<HostName | "files", number>;
	handler: number;
}

export const HOST_LIMITS: HostLimits = {
	calls: {
		read_file: 5,
		write_file: 5,
		list_files: 5,
		files: 5,
		fetch: 10,
		complete: 60,
	},
	handler: 90,
};

/** Where a stop comes from, and the limits of the host calls. */
export interface RunOptions {
	signal?: AbortSignal;
	limits?: HostLimits;
}

class Stopped extends Error {}

export class HandlerFailed {
	constructor(
		readonly handler: string,
		readonly kind: "missing" | "raised" | "state",
		readonly message: string,
	) {}
}

/**
 * Run the handler for `name` and return the new state, or why it failed. Its
 * host calls go to `host`, each within its limit. Once `signal` aborts, the
 * handler stops and makes no further call.
 */
export async function act(
	pool: Monty,
	app: App,
	state: State,
	name: string,
	context: State,
	host: Calls,
	options: RunOptions = {},
): Promise<State | HandlerFailed> {
	if (!Object.hasOwn(app.handlers, name)) {
		return new HandlerFailed(name, "missing", `no handler named '${name}'`);
	}
	return run(pool, app.handlers[name], name, state, context, host, options);
}

/** The state the app starts with: its `start` hook run on the initial data, or the initial data. */
export async function start(
	pool: Monty,
	app: App,
	host: Calls,
	options: RunOptions = {},
): Promise<State | HandlerFailed> {
	const hook = app.hooks?.start;
	if (hook === undefined) return app.data;
	return run(pool, hook, "hooks.start", app.data, {}, host, options);
}

async function run(
	pool: Monty,
	source: string,
	name: string,
	state: State,
	context: State,
	host: Calls,
	{ signal, limits = HOST_LIMITS }: RunOptions,
): Promise<State | HandlerFailed> {
	const ends = Date.now() + limits.handler * 1000;
	let value: unknown;
	try {
		if (signal?.aborted) throw new Stopped();
		const session = await pool.checkout({ limits: LIMITS });
		try {
			await session.feedRun(source);
			let snapshot = await session.feedStart("handle(state, event)", {
				inputs: { state, event: context },
			});
			const files = host.files();
			while (!(snapshot instanceof MontyComplete)) {
				snapshot = await answer(snapshot, host, files, limits, ends, signal);
			}
			value = snapshot.output;
		} finally {
			await session.close();
		}
	} catch (error) {
		if (error instanceof Stopped) {
			return new HandlerFailed(name, "raised", "the app stopped");
		}
		if (!(error instanceof MontyError)) throw error;
		return new HandlerFailed(name, "raised", describe(error));
	}
	try {
		if (!(value instanceof Map)) throw new NotJson("is not a JSON object");
		return toJson(value) as State;
	} catch (error) {
		return new HandlerFailed(
			name,
			"state",
			`the new state ${(error as NotJson).message}`,
		);
	}
}

/**
 * Answers one suspension: a host call with its result or error, a host
 * function's name as that function, a sleep within the handler's budget, a
 * call on the app's files from `files`, anything else as `feedRun` does.
 * Nothing starts once the budget is spent, and a sleep past it raises
 * TimeoutError in the handler.
 */
async function answer(
	snapshot: Exclude<Snapshot, MontyComplete>,
	host: Calls,
	files: FileCalls,
	limits: HostLimits,
	ends: number,
	signal: AbortSignal | undefined,
): Promise<Snapshot> {
	if (signal?.aborted) throw new Stopped();
	const left = (ends - Date.now()) / 1000;
	const spent = `the handler took longer than ${limits.handler} s`;
	if (
		snapshot instanceof NameLookupSnapshot &&
		Object.hasOwn(PARAMETERS, snapshot.variableName)
	) {
		return snapshot.resume(snapshot.variableName);
	}
	if (
		snapshot instanceof FunctionSnapshot &&
		snapshot.isOsFunction &&
		snapshot.functionName === "system.sleep"
	) {
		const asked = Number(snapshot.args[0]);
		const slept = Math.max(0, Math.min(asked, left));
		await within(
			new Promise((resolve) => setTimeout(resolve, slept * 1000)),
			slept + 1,
			spent,
			signal,
		);
		return asked > left
			? snapshot.resumeError(new HostError("TimeoutError", spent))
			: snapshot.resume(null);
	}
	if (
		!(snapshot instanceof FunctionSnapshot) ||
		!(snapshot.isOsFunction
			? onAPath(snapshot.functionName)
			: Object.hasOwn(PARAMETERS, snapshot.functionName))
	) {
		// Monty answers these at once: undefined names, refused OS calls.
		return snapshot.resumeAuto();
	}
	if (left <= 0) {
		return snapshot.resumeError(new HostError("TimeoutError", spent));
	}
	const name = snapshot.functionName;
	const limit = snapshot.isOsFunction ? "files" : (name as HostName);
	const own = limits.calls[limit];
	const [seconds, late] =
		own <= left ? [own, `${limit} took longer than ${own} s`] : [left, spent];
	const until = Date.now() + seconds * 1000;
	const bound: Bound = (call) =>
		within(call, (until - Date.now()) / 1000, late, signal);
	let result: unknown;
	try {
		result = await (snapshot.isOsFunction
			? files(name, snapshot.args, bound)
			: bound(host[name as HostName](snapshot.args, snapshot.kwargs)));
	} catch (error) {
		if (error instanceof Stopped) throw error;
		return snapshot.resumeError(error);
	}
	return snapshot.resume(result);
}

/** The call's outcome, a TimeoutError after `seconds`, or Stopped once `signal` aborts. */
export function within<T>(
	call: Promise<T>,
	seconds: number,
	late: string,
	signal: AbortSignal | undefined,
): Promise<T> {
	return new Promise<T>((resolve, reject) => {
		const settle = (done: () => void) => {
			clearTimeout(timer);
			signal?.removeEventListener("abort", stop);
			done();
		};
		const stop = () => settle(() => reject(new Stopped()));
		const timer = setTimeout(
			() => settle(() => reject(new HostError("TimeoutError", late))),
			Math.max(0, seconds * 1000),
		);
		if (signal?.aborted) stop();
		signal?.addEventListener("abort", stop, { once: true });
		call.then(
			(value) => settle(() => resolve(value)),
			(error) => settle(() => reject(error)),
		);
	});
}

class NotJson extends Error {}

/** A Python value from Monty as JSON: a dict arrives as a Map, a tuple as an Array marked `__tuple__`. */
function toJson(value: unknown): unknown {
	if (value === null || typeof value === "string") return value;
	if (typeof value === "boolean") return value;
	if (typeof value === "number" && Number.isFinite(value)) return value;
	if (typeof value === "bigint") {
		throw new NotJson(`holds an integer beyond ±2**53: ${value}`);
	}
	if (Array.isArray(value) && !Object.hasOwn(value, "__tuple__")) {
		return value.map(toJson);
	}
	if (!(value instanceof Map)) throw new NotJson("is not a JSON object");
	const entries: [string, unknown][] = [];
	for (const [key, item] of value) {
		if (typeof key !== "string") throw new NotJson("is not a JSON object");
		entries.push([key, toJson(item)]);
	}
	// fromEntries keeps `__proto__` as a key. Assigning it sets the prototype.
	return Object.fromEntries(entries);
}
