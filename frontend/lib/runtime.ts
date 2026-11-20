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
	const json = value instanceof Map ? toJson(value) : NOT_JSON;
	if (json === NOT_JSON) {
		return {
			handler: name,
			kind: "state",
			message: `the new state is not a JSON object: ${String(value)}`,
		};
	}
	return json as State;
}

export function describe(error: MontyError): string {
	return error.display("type-msg");
}

const NOT_JSON = Symbol("not JSON");

/** A Python value from Monty as JSON: a dict arrives as a Map, a tuple as an Array marked `__tuple__`. */
function toJson(value: unknown): unknown {
	if (value === null || typeof value === "string") return value;
	if (typeof value === "boolean") return value;
	if (typeof value === "number")
		return Number.isFinite(value) ? value : NOT_JSON;
	if (Array.isArray(value)) {
		if (Object.hasOwn(value, "__tuple__")) return NOT_JSON;
		const items = value.map(toJson);
		return items.includes(NOT_JSON) ? NOT_JSON : items;
	}
	if (!(value instanceof Map)) return NOT_JSON;
	const entries: [string, unknown][] = [];
	for (const [key, item] of value) {
		const json = toJson(item);
		if (typeof key !== "string" || json === NOT_JSON) return NOT_JSON;
		entries.push([key, json]);
	}
	// fromEntries keeps `__proto__` as a key. Assigning it sets the prototype.
	return Object.fromEntries(entries);
}
