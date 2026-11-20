import { type Monty, MontyError } from "@pydantic/monty/wasm";

export type State = Record<string, unknown>;

export interface App {
	data: State;
	components: Record<string, unknown>[];
	handlers: Record<string, string>;
}

export interface HandlerFailed {
	handler: string;
	kind: "missing" | "raised" | "state";
	message: string;
}

/** The limits of `LIMITS` in haiku/love/app.py. */
export const LIMITS = { maxFeedDurationSecs: 2, maxMemory: 64 * 1024 * 1024 };

/** Run the handler for `name` and return the new state, or why it failed. */
export async function act(
	pool: Monty,
	app: App,
	state: State,
	name: string,
	context: State,
): Promise<State | HandlerFailed> {
	if (!Object.hasOwn(app.handlers, name)) {
		return {
			handler: name,
			kind: "missing",
			message: `no handler named '${name}'`,
		};
	}
	let value: unknown;
	try {
		await using session = await pool.checkout({ limits: LIMITS });
		await session.feedRun(app.handlers[name]);
		value = await session.feedRun("handle(state, event)", {
			inputs: { state, event: context },
		});
	} catch (error) {
		if (!(error instanceof MontyError)) throw error;
		return { handler: name, kind: "raised", message: describe(error) };
	}
	try {
		if (!(value instanceof Map)) throw new NotJson("is not a JSON object");
		return toJson(value) as State;
	} catch (error) {
		return {
			handler: name,
			kind: "state",
			message: `the new state ${(error as NotJson).message}`,
		};
	}
}

export function describe(error: MontyError): string {
	return error.display("type-msg");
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
