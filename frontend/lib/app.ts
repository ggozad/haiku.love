import {
	type ActionListener,
	MessageProcessor,
	type ProcessableMessage,
	STRICT_VALIDATION,
} from "@a2ui/web_core";
import { basicCatalog } from "@a2ui/web_core/catalogs/basic/v1";
import { getComponentReferences } from "@a2ui/web_core/validating";
import { type Monty, MontyError } from "@pydantic/monty/wasm";

export type State = Record<string, unknown>;
export type Component = Record<string, unknown>;

/** An app: its initial data model, one A2UI surface, and a Monty handler per action. */
export interface App {
	data: State;
	components: Component[];
	handlers: Record<string, string>;
}

export const PROTOCOL_VERSION = "1.0";
export const CATALOG_ID =
	"https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json";
export const SURFACE_ID = "app";
/** The limits of `LIMITS` in haiku/love/app.py. */
export const LIMITS = { maxFeedDurationSecs: 2, maxMemory: 64 * 1024 * 1024 };

export function message(
	kind: string,
	body: Record<string, unknown> = {},
): ProcessableMessage {
	return {
		version: PROTOCOL_VERSION,
		[kind]: { surfaceId: SURFACE_ID, ...body },
	} as ProcessableMessage;
}

/** The A2UI messages that create the app's surface with its data model. */
export function operations(app: App) {
	return [
		message("createSurface", { catalogId: CATALOG_ID }),
		message("updateComponents", { components: app.components }),
		// The renderer writes into the data it holds.
		message("updateDataModel", { path: "/", value: structuredClone(app.data) }),
	];
}

export function processor(listener?: ActionListener) {
	return new MessageProcessor([basicCatalog], listener, {
		validationConfig: STRICT_VALIDATION,
		version: "v1.0",
	});
}

/** The action name a component sends, if it sends one. */
export function actionName(component: Component): string | undefined {
	const action = component.action;
	if (!isObject(action)) return undefined;
	const event = action.event;
	if (!isObject(event) || typeof event.name !== "string") return undefined;
	return event.name;
}

/** Why the app cannot run: its shape, A2UI errors, components placed more than once, actions with no handler, handlers that do not load. */
export async function validationErrors(
	pool: Monty,
	value: unknown,
): Promise<string[]> {
	const shape = shapeErrors(value);
	if (shape.length > 0) return shape;
	const app = value as App;
	const errors = processor()
		.processMessagesWithErrors(operations(app))
		.map(({ error }) => `A2UI: ${error.message}`);
	if (errors.length === 0) errors.push(...placementErrors(app.components));
	const names = new Set(
		app.components.map(actionName).filter((name) => name !== undefined),
	);
	for (const name of names) {
		if (!Object.hasOwn(app.handlers, name)) {
			errors.push(`action '${name}' has no handler`);
		}
	}
	for (const [name, source] of Object.entries(app.handlers)) {
		try {
			const session = await pool.checkout({ limits: LIMITS });
			try {
				await session.feedRun(source);
				await session.feedRun("handle");
			} finally {
				await session.close();
			}
		} catch (error) {
			if (!(error instanceof MontyError)) throw error;
			errors.push(`handler '${name}': ${describe(error)}`);
		}
	}
	return errors;
}

/** Components referenced by more than one parent, which the renderer draws in each. */
function placementErrors(components: Component[]): string[] {
	const places = new Map<string, string[]>();
	for (const component of components) {
		for (const [ref, path] of getComponentReferences(component, basicCatalog)) {
			places.set(ref, [...(places.get(ref) ?? []), `${component.id}.${path}`]);
		}
	}
	return [...places]
		.filter(([, paths]) => paths.length > 1)
		.map(([ref, paths]) => {
			const error = `component '${ref}' is placed more than once, by ${paths.join(" and ")}: a component goes in one place.`;
			return paths.some((path) => path.endsWith(".trigger"))
				? `${error} A Modal shows its trigger where the Modal is placed.`
				: error;
		});
}

function shapeErrors(app: unknown): string[] {
	if (!isObject(app)) return ["the app is not an object"];
	const unknown = Object.keys(app).filter(
		(key) => !["data", "components", "handlers"].includes(key),
	);
	if (unknown.length > 0) return [`the app has an unknown key '${unknown[0]}'`];
	if (!isObject(app.data)) return ["the app's data is not an object"];
	if (!Array.isArray(app.components)) {
		return ["the app's components are not a list"];
	}
	if (!app.components.every(isObject)) {
		return ["the app's components are not a list of objects"];
	}
	if (!isObject(app.handlers)) return ["the app's handlers are not an object"];
	return Object.entries(app.handlers)
		.filter(([, source]) => typeof source !== "string")
		.map(([name]) => `handler '${name}' is not a string`);
}

function isObject(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function describe(error: MontyError): string {
	return error.display("type-msg");
}
