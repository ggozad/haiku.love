import { type Monty, MontyError } from "@pydantic/monty/wasm";
import { type App, describe, LIMITS, type State } from "./app";

export class HandlerFailed {
	constructor(
		readonly handler: string,
		readonly kind: "missing" | "raised" | "state",
		readonly message: string,
	) {}
}

/** Run the handler for `name` and return the new state, or why it failed. */
export async function act(
	pool: Monty,
	app: App,
	state: State,
	name: string,
	context: State,
): Promise<State | HandlerFailed> {
	if (!Object.hasOwn(app.handlers, name)) {
		return new HandlerFailed(name, "missing", `no handler named '${name}'`);
	}
	let value: unknown;
	try {
		const session = await pool.checkout({ limits: LIMITS });
		try {
			await session.feedRun(app.handlers[name]);
			value = await session.feedRun("handle(state, event)", {
				inputs: { state, event: context },
			});
		} finally {
			await session.close();
		}
	} catch (error) {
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
