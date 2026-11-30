import {
	A2uiError,
	type ActionPayload,
	type ComponentNode,
	isComponentNode,
	isWritable,
	NodeResolver,
	peekValue,
	type ResolvedBinding,
	type SurfaceModel,
} from "@a2ui/web_core";
import type { Monty } from "@pydantic/monty/wasm";
import {
	type App,
	actionName,
	clicked,
	fileName,
	MAX_FILE_BYTES,
	markers,
	message,
	operations,
	processor,
	type State,
	SURFACE_ID,
} from "./app";
import type { Calls } from "./host";
import { act, HandlerFailed, start } from "./runtime";

const INPUTS = new Set([
	"TextField",
	"CheckBox",
	"ChoicePicker",
	"Slider",
	"DateTimeInput",
]);

/** Type `value` into the input bound to the data path `fill`. */
export interface Fill {
	fill: string;
	value: unknown;
}

/**
 * Press the `item`-th component, in tree order, that sends the action `press`.
 *
 * `within` narrows the senders to those inside a component of that type
 * (for a Modal, inside its content). With `disabled`, the step asserts the
 * sender is rendered and disabled by its checks, and presses nothing.
 */
export interface Press {
	press: string;
	item?: number;
	within?: string;
	disabled?: boolean;
}

/** Upload a text file named `name` through the FileUpload bound to the data path `upload`. */
export interface Upload {
	upload: string;
	name: string;
	content: string;
}

/** Click the Map whose value binds the data path `pick`: on the map at `lat` and `lng`, or on the marker of the place at `index` in its list. */
export type Pick =
	| { pick: string; lat: number; lng: number; index?: undefined }
	| { pick: string; index: number; lat?: undefined; lng?: undefined };

export type Step = Fill | Press | Upload | Pick;

export interface NotReachable {
	kind: "unreachable";
	step: number;
	message: string;
}

/** The renderer refused a filled value or a handler's new state. */
export interface Rejected {
	kind: "rejected";
	step: number;
	message: string;
}

export type Failure = NotReachable | Rejected | HandlerFailed;

/** The state it started from, the final state, the state after each step that ran, and the failure that stopped it. */
export interface Played {
	start: State;
	state: State;
	states: State[];
	failure?: Failure;
}

interface Placed {
	node: ComponentNode;
	ancestors: ComponentNode[];
}

/**
 * Play the script through the app's surface, the way a renderer would, from
 * the state its start hook gives.
 *
 * The app must pass `validationErrors()`. Stops at the first step that fails.
 */
export async function play(
	pool: Monty,
	app: App,
	script: Step[],
	host: Calls,
): Promise<Played> {
	const started = await start(pool, app, host);
	if (started instanceof HandlerFailed) {
		return { start: app.data, state: app.data, states: [], failure: started };
	}
	const sent: ActionPayload[] = [];
	const rendering = processor((action) => {
		sent.push(action);
	});
	rendering.processMessages(operations({ ...app, data: started }));
	// The app passed validationErrors(), so its surface exists.
	const surface = rendering.model.getSurface(SURFACE_ID) as SurfaceModel;
	return drive(app, script, {
		surface,
		sent,
		async store(name, content) {
			try {
				await host.files()(
					"Path.write_text",
					[`/files/${name}`, content],
					(call) => call,
				);
			} catch (error) {
				const { name: type, message } = error as Error;
				return new HandlerFailed("upload", "raised", `${type}: ${message}`);
			}
		},
		async run(action) {
			const result = await act(
				pool,
				app,
				structuredClone(surface.dataModel.get("/")),
				action.name,
				action.context as State,
				host,
			);
			if (result instanceof HandlerFailed) return result;
			rendering.processMessages([
				message("updateDataModel", { path: "/", value: result }),
			]);
		},
	});
}

/** A rendered surface for steps to drive. */
export interface Driven {
	surface: SurfaceModel;
	/** Where the surface's processor puts each action it sends. */
	sent: ActionPayload[];
	/** Runs an action's handler into the surface's data: the failure, if any. */
	run(action: ActionPayload): Promise<HandlerFailed | undefined>;
	/** Stores an uploaded file: the failure, if any. */
	store(name: string, content: string): Promise<HandlerFailed | undefined>;
}

/**
 * Take the steps on a rendered surface of the app. `before` runs before each
 * step, and the steps stop early, with no failure, once it returns false.
 */
export async function drive(
	app: App,
	script: Step[],
	driven: Driven,
	before: () => Promise<boolean> = async () => true,
): Promise<Played> {
	const { surface, sent } = driven;
	const resolver = new NodeResolver(surface, surface.defaultCatalog as never);
	const root = peekValue(resolver.rootNode) as ComponentNode;
	const names = new Map(
		app.components.map((component) => [component.id, actionName(component)]),
	);

	const state = (): State => structuredClone(surface.dataModel.get("/"));
	const start = state();

	async function take(index: number, step: Step): Promise<Failure | undefined> {
		const placed = [...walk(root, [])];
		if ("fill" in step) {
			const input = placed.find(
				({ node }) => INPUTS.has(node.type) && boundTo(node, step.fill),
			);
			if (input === undefined) {
				return unreachable(index, `no input is bound to '${step.fill}'`);
			}
			(prop(input.node, "value") as { set: (value: unknown) => void }).set(
				step.value,
			);
			return undefined;
		}
		if ("upload" in step) return upload(index, step, placed);
		if ("pick" in step) return pick(index, step, placed);
		const senders = placed.filter(
			({ node, ancestors }) =>
				node.type === "Button" &&
				names.get(node.componentId) === step.press &&
				(step.within === undefined || inside(node, ancestors, step.within)),
		);
		const where = step.within ? ` within a ${step.within}` : "";
		const item = step.item ?? 0;
		const sender = senders.at(item)?.node;
		if (sender === undefined) {
			const count = senders.length;
			const which = item < 0 ? `${-item} from the end` : `${item + 1}`;
			return unreachable(
				index,
				count === 0
					? `no component${where} sends '${step.press}'`
					: `'${step.press}' is sent by ${count} component${count > 1 ? "s" : ""}${where}, not ${which}`,
			);
		}
		const valid = prop(sender, "isValid") !== false;
		if (step.disabled) {
			return valid
				? unreachable(index, `'${step.press}' is enabled`)
				: undefined;
		}
		if (!valid) {
			const errors = prop(sender, "validationErrors") as string[];
			return unreachable(
				index,
				`'${step.press}' is disabled: ${errors.join("; ")}`,
			);
		}
		return send(sender, index, step.press);
	}

	async function upload(
		index: number,
		step: Upload,
		placed: Placed[],
	): Promise<Failure | undefined> {
		const found = placed.find(
			({ node }) => node.type === "FileUpload" && boundTo(node, step.upload),
		);
		if (found === undefined) {
			return unreachable(index, `no FileUpload is bound to '${step.upload}'`);
		}
		if (new TextEncoder().encode(step.content).length > MAX_FILE_BYTES) {
			return {
				kind: "rejected",
				step: index,
				message: `the file is over ${MAX_FILE_BYTES} bytes`,
			};
		}
		const name = fileName(step.name);
		const failed = await driven.store(name, step.content);
		if (failed !== undefined) return failed;
		(prop(found.node, "value") as { set: (value: unknown) => void }).set(name);
		return send(found.node, index, names.get(found.node.componentId) as string);
	}

	async function pick(
		index: number,
		step: Pick,
		placed: Placed[],
	): Promise<Failure | undefined> {
		if (!isPick(step)) {
			return {
				kind: "rejected",
				step: index,
				message: "a pick gives lat and lng in range, or an index of at least 0",
			};
		}
		const found = placed.find(
			({ node }) => node.type === "Map" && boundTo(node, step.pick),
		);
		if (found === undefined) {
			return unreachable(index, `no Map is bound to '${step.pick}'`);
		}
		let at: Record<string, number>;
		if (step.index === undefined) {
			at = clicked(step.lat, step.lng);
		} else {
			const data = prop(found.node, "data") as ResolvedBinding<unknown>;
			const marker = markers(data.value).find((m) => m.index === step.index);
			if (marker === undefined) {
				return unreachable(
					index,
					`the Map bound to '${step.pick}' has no marker at index ${step.index}`,
				);
			}
			at = { lat: marker.lat, lng: marker.lng, index: step.index };
		}
		(prop(found.node, "value") as { set: (value: unknown) => void }).set(at);
		return send(found.node, index, names.get(found.node.componentId) as string);
	}

	async function send(
		sender: ComponentNode,
		index: number,
		name: string,
	): Promise<Failure | undefined> {
		sent.length = 0;
		await (prop(sender, "action") as () => Promise<void>)();
		if (sent.length === 0) {
			return unreachable(index, `the renderer rejected '${name}'`);
		}
		return driven.run(sent[0]);
	}

	const states: State[] = [];
	for (const [index, step] of script.entries()) {
		if (!(await before())) break;
		let failure: Failure | undefined;
		try {
			failure = await take(index, step);
		} catch (error) {
			if (!(error instanceof A2uiError)) throw error;
			failure = { kind: "rejected", step: index, message: error.message };
		}
		if (failure !== undefined) {
			return { start, state: state(), states, failure };
		}
		states.push(state());
	}
	return { start, state: state(), states };
}

/** One line on why the steps stopped. */
export function failureText(failure: Failure): string {
	return failure instanceof HandlerFailed
		? `handler '${failure.handler}': ${failure.message}`
		: failure.message;
}

/** Whether a pick is one Python's Pick model takes: lat and lng in range, or an index of at least 0. */
function isPick({ lat, lng, index }: Pick): boolean {
	const within = (value: unknown, limit: number) =>
		typeof value === "number" && Math.abs(value) <= limit;
	if (index === undefined) return within(lat, 90) && within(lng, 180);
	return (
		lat === undefined &&
		lng === undefined &&
		Number.isInteger(index) &&
		index >= 0
	);
}

function unreachable(step: number, message: string): NotReachable {
	return { kind: "unreachable", step, message };
}

function prop(node: ComponentNode, name: string): unknown {
	return peekValue(node.props)[name];
}

function* walk(
	node: ComponentNode,
	ancestors: ComponentNode[],
): Generator<Placed> {
	yield { node, ancestors };
	for (const value of Object.values(peekValue(node.props))) {
		for (let child of Array.isArray(value) ? value : [value]) {
			// A Tabs entry holds its child node in an object.
			if (!isComponentNode(child) && typeof child === "object" && child) {
				child = (child as { child?: unknown }).child;
			}
			if (isComponentNode(child)) yield* walk(child, [...ancestors, node]);
		}
	}
}

/** Whether an ancestor is a `kind`. Inside a Modal means inside its content. */
function inside(
	node: ComponentNode,
	ancestors: ComponentNode[],
	kind: string,
): boolean {
	const chain = [...ancestors, node];
	return ancestors.some(
		(parent, i) =>
			parent.type === kind &&
			(kind !== "Modal" || prop(parent, "content") === chain[i + 1]),
	);
}

function boundTo(node: ComponentNode, path: string): boolean {
	const binding = prop(node, "value") as ResolvedBinding<unknown> | undefined;
	if (!(binding instanceof Object) || !isWritable(binding)) return false;
	if (binding.path.startsWith("/")) return binding.path === path;
	return `${node.dataPath.replace(/\/$/, "")}/${binding.path}` === path;
}
