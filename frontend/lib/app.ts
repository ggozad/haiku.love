import {
	type ActionListener,
	MessageProcessor,
	type ProcessableMessage,
	STRICT_VALIDATION,
} from "@a2ui/web_core";
import { basicCatalog } from "@a2ui/web_core/catalogs/basic/v1";
import {
	ActionSchema,
	DynamicStringSchema,
	DynamicValueSchema,
} from "@a2ui/web_core/v1_0";
import { getComponentReferences } from "@a2ui/web_core/validating";
import { type Monty, MontyError } from "@pydantic/monty/wasm";
import { z } from "zod";

export type State = Record<string, unknown>;
export type Component = Record<string, unknown>;

/** What an app may use: its files in /files, fetch from these origins, complete. */
export interface Grants {
	files?: boolean;
	fetch?: string[];
	complete?: boolean;
}

/**
 * An app: its initial data model, one A2UI surface, a Monty handler per
 * action, its grants, starting files and hooks. The `start` hook is a handler
 * run on the initial data when the app starts.
 */
export interface App {
	data: State;
	components: Component[];
	handlers: Record<string, string>;
	grants?: Grants;
	files?: Record<string, string>;
	hooks?: { start?: string };
}

export const PROTOCOL_VERSION = "1.0";
export const CATALOG_ID = "https://haiku.love/catalogs/app/v1/catalog.json";

/** A button that stores the user's text file under its name, writes the name to `value`'s path and sends `action`. */
export const FileUploadApi = {
	name: "FileUpload",
	schema: z
		.object({
			label: DynamicStringSchema,
			value: DynamicStringSchema,
			action: ActionSchema,
		})
		.strict(),
};

/** A button that saves the app's file named `file` to the user's computer. */
export const FileDownloadApi = {
	name: "FileDownload",
	schema: z
		.object({ label: DynamicStringSchema, file: DynamicStringSchema })
		.strict(),
};

/** A chart of the list of objects bound to `data`: `x` names each point's x value or a pie slice's label, `y` the values drawn, one series each. */
export const ChartApi = {
	name: "Chart",
	schema: z
		.object({
			kind: z.enum(["line", "bar", "area", "scatter", "pie"]),
			data: DynamicValueSchema,
			x: z.string(),
			y: z.array(z.string()).min(1),
		})
		.strict(),
};

/** A map of the places in the list bound to `data`: a click writes {lat, lng}, or {lat, lng, index} on a marker, to `value`'s path and sends `action`. */
export const MapApi = {
	name: "Map",
	schema: z
		.object({
			data: DynamicValueSchema,
			value: DynamicValueSchema.optional(),
			action: ActionSchema.optional(),
		})
		.strict(),
};

/** The basic catalog with the file components, the Chart and the Map, as `CATALOG` in app.py. */
export const CATALOG = basicCatalog.derive({
	catalogId: CATALOG_ID,
	components: [
		...basicCatalog.components.values(),
		FileUploadApi,
		FileDownloadApi,
		ChartApi,
		MapApi,
	] as never,
});
const FILE_COMPONENTS = new Set([FileUploadApi.name, FileDownloadApi.name]);
export const SURFACE_ID = "app";
/** The limits of `LIMITS` in haiku/love/app.py. */
export const LIMITS = { maxFeedDurationSecs: 2, maxMemory: 64 * 1024 * 1024 };
/** A lower-case DNS name, an IPv4 address or a bracketed IPv6 one, as browsers write them; `ORIGIN` in app.py. */
const ORIGIN =
	/^https?:\/\/([a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*|\[[0-9a-f:]+\])(:[1-9][0-9]{0,4})?$/;
export const FILE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;

/** The plain file name an uploaded file is stored under, as `file_name` in app.py. */
export function fileName(uploaded: string): string {
	const name = uploaded
		.replace(/[^A-Za-z0-9._-]/gu, "_")
		.replace(/^[^A-Za-z0-9]+/, "")
		.slice(0, 100);
	return name || "file";
}
export const MAX_FILE_BYTES = 64 * 1024;

/** A URL's origin, scheme://host[:port] without a default port, or undefined when it has no http or https one. */
export function origin(url: string): string | undefined {
	let parsed: URL;
	try {
		parsed = new URL(url);
	} catch {
		return undefined;
	}
	if (
		!["http:", "https:"].includes(parsed.protocol) ||
		parsed.username ||
		parsed.password
	) {
		return undefined;
	}
	return parsed.origin;
}

/** Origins that are not origins, file names that are not plain, files over the size limit, file components without the files grant, charts whose data is not a binding or whose pie has several y keys, and maps whose data, value or action is not as the Map takes them. */
export function grantErrors(app: App): string[] {
	const errors = (app.grants?.fetch ?? [])
		.filter((url) => !ORIGIN.test(url) || origin(url) !== url)
		.map(
			(url) =>
				`grants: '${url}' is not an origin, scheme://host[:port] with http or https and nothing after`,
		);
	for (const [name, text] of Object.entries(app.files ?? {})) {
		if (!FILE_NAME.test(name)) {
			errors.push(
				`file '${name}': a file name is letters, digits, '.', '_' and '-', starting with a letter or digit, at most 100 characters`,
			);
		} else if (new TextEncoder().encode(text).length > MAX_FILE_BYTES) {
			errors.push(`file '${name}' is over ${MAX_FILE_BYTES} bytes`);
		}
	}
	for (const upload of app.components) {
		if (upload.component !== FileUploadApi.name) continue;
		const { id, value } = upload;
		if (!isBinding(value)) {
			errors.push(
				`component '${id}': a FileUpload's value binds the path its file's name is written to`,
			);
		}
		if (actionName(upload) === undefined) {
			errors.push(
				`component '${id}': a FileUpload's action sends an event to a handler`,
			);
		}
	}
	for (const chart of app.components) {
		if (chart.component !== ChartApi.name) continue;
		if (!isBinding(chart.data)) {
			errors.push(
				`component '${chart.id}': a Chart's data binds the path of its list of points`,
			);
		}
		if (chart.kind === "pie" && Array.isArray(chart.y) && chart.y.length > 1) {
			errors.push(`component '${chart.id}': a pie Chart takes one y key`);
		}
	}
	for (const map of app.components) {
		if (map.component === MapApi.name) errors.push(...mapErrors(map));
	}
	if (!app.grants?.files) {
		for (const { id, component } of app.components) {
			if (FILE_COMPONENTS.has(component as string)) {
				errors.push(`component '${id}': a ${component} needs the files grant`);
			}
		}
	}
	return errors;
}

function mapErrors(map: Component): string[] {
	const errors: string[] = [];
	if (!isBinding(map.data)) {
		errors.push("a Map's data binds the path of its list of places");
	}
	if (Object.hasOwn(map, "value") !== Object.hasOwn(map, "action")) {
		errors.push("a Map's value and action come together");
	} else if (Object.hasOwn(map, "value")) {
		if (!isBinding(map.value)) {
			errors.push("a Map's value binds the path its place is written to");
		}
		if (actionName(map) === undefined) {
			errors.push("a Map's action sends an event to a handler");
		}
	}
	return errors.map((error) => `component '${map.id}': ${error}`);
}

/** A place in a Map's list with coordinates in range, and its index in the list. */
export interface Marker {
	index: number;
	lat: number;
	lng: number;
	label?: string;
}

// ASCII only, as in app.py.
const COORDINATE = /^ *[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)? *$/;

/** A finite number, or a string of a plain decimal as that number, else null. */
export function coordinate(value: unknown): number | null {
	const number =
		typeof value === "string" && COORDINATE.test(value) ? Number(value) : value;
	return typeof number === "number" && Number.isFinite(number) ? number : null;
}

/** The items of a Map's list with coordinates in range, each with its index in the list and its label as text. */
export function markers(places: unknown): Marker[] {
	if (!Array.isArray(places)) return [];
	return places.flatMap((place, index) => {
		if (!isObject(place)) return [];
		const lat = coordinate(place.lat);
		const lng = coordinate(place.lng);
		if (
			lat === null ||
			lng === null ||
			Math.abs(lat) > 90 ||
			Math.abs(lng) > 180
		) {
			return [];
		}
		const { label } = place;
		const text =
			typeof label === "string" || typeof label === "number"
				? String(label)
				: undefined;
		return [{ index, lat, lng, label: text }];
	});
}

/** A click's coordinates as written: 6 decimals, a tie away from zero, -0 as 0. */
export function clicked(
	lat: number,
	lng: number,
): { lat: number; lng: number } {
	const rounded = (value: number) => Number(value.toFixed(6)) || 0;
	return { lat: rounded(lat), lng: rounded(lng) };
}

function isBinding(value: unknown): boolean {
	return isObject(value) && typeof value["@path"] === "string";
}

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

/** A processor for the app's surface, on `catalog`: the app's catalog, or one with the same id that renders it. */
export function processor(listener?: ActionListener, catalog = CATALOG) {
	return new MessageProcessor([catalog], listener, {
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

/** Why the app cannot run: its shape, A2UI errors, components placed more than once, actions with no handler, handlers and hooks that do not load, grants and files. */
export async function validationErrors(
	pool: Monty,
	value: unknown,
): Promise<string[]> {
	const shape = shapeErrors(value);
	if (shape.length > 0) return shape;
	const app = value as App;
	const errors = surfaceErrors(app);
	const sources = [
		...Object.entries(app.handlers).map((entry) => ["handler", ...entry]),
		...Object.entries(app.hooks ?? {}).map((entry) => ["hook", ...entry]),
	];
	for (const [kind, name, source] of sources) {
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
			errors.push(`${kind} '${name}': ${describe(error)}`);
		}
	}
	return [...errors, ...grantErrors(app)];
}

/** The surface's A2UI errors, components placed more than once, and actions with no handler: what needs no Monty to find. */
export function surfaceErrors(app: App): string[] {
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
	return errors;
}

/** Components referenced by more than one parent, which the renderer draws in each. */
function placementErrors(components: Component[]): string[] {
	const places = new Map<string, string[]>();
	for (const component of components) {
		for (const [ref, path] of getComponentReferences(component, CATALOG)) {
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

export function shapeErrors(app: unknown): string[] {
	if (!isObject(app)) return ["the app is not an object"];
	const unknown = Object.keys(app).filter(
		(key) =>
			!["data", "components", "handlers", "grants", "files", "hooks"].includes(
				key,
			),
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
	const handlers = Object.entries(app.handlers)
		.filter(([, source]) => typeof source !== "string")
		.map(([name]) => `handler '${name}' is not a string`);
	if (handlers.length > 0) return handlers;
	const grants = "grants" in app ? app.grants : {};
	if (!isObject(grants)) return ["the app's grants are not an object"];
	const extra = Object.keys(grants).find(
		(key) => !["files", "fetch", "complete"].includes(key),
	);
	if (extra !== undefined)
		return [`the app's grants have an unknown key '${extra}'`];
	for (const key of ["files", "complete"]) {
		if (key in grants && typeof grants[key] !== "boolean") {
			return [`the app's grants.${key} is not true or false`];
		}
	}
	const fetch = "fetch" in grants ? grants.fetch : [];
	if (
		!Array.isArray(fetch) ||
		!fetch.every((origin) => typeof origin === "string")
	) {
		return ["the app's grants.fetch is not a list of strings"];
	}
	const hooks = "hooks" in app ? app.hooks : {};
	if (!isObject(hooks)) return ["the app's hooks are not an object"];
	const hook = Object.keys(hooks).find((key) => key !== "start");
	if (hook !== undefined)
		return [`the app's hooks have an unknown key '${hook}'`];
	if ("start" in hooks && typeof hooks.start !== "string") {
		return ["the app's hooks.start is not a string"];
	}
	const files = "files" in app ? app.files : {};
	if (!isObject(files)) return ["the app's files are not an object"];
	return Object.entries(files)
		.filter(([, text]) => typeof text !== "string")
		.map(([name]) => `file '${name}' is not a string`);
}

function isObject(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function describe(error: MontyError): string {
	return error.display("type-msg");
}
