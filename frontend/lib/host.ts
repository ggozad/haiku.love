import { MontyFileHandle } from "@pydantic/monty/wasm";
import { type App, FILE_NAME, origin } from "./app";
import { type Backend, HostCallFailed } from "./backend";

export type HostName =
	| "read_file"
	| "write_file"
	| "list_files"
	| "fetch"
	| "complete";

/** The host functions a handler calls. Each resolves to what the handler gets, or rejects with a HostError. */
export interface Host {
	read_file(path: string): Promise<string>;
	write_file(path: string, content: string): Promise<null>;
	fetch(url: string): Promise<string>;
	complete(prompt: string): Promise<string>;
	/** The files written so far, by name, for showing. */
	list(): Promise<Record<string, string>>;
}

/** An error the handler sees as the Python exception named `type`. */
export class HostError extends Error {
	constructor(type: string, message: string) {
		super(message);
		this.name = type;
	}
}

/** What a fixture host answers with: files at the start, a body per URL, model replies in order. */
export interface Fixture {
	files?: Record<string, string>;
	responses?: Record<string, string>;
	completions?: string[];
}

/** Deterministic host functions from a fixture, as host.py's Host. */
export class FixtureHost implements Host {
	readonly files: Record<string, string>;
	readonly prompts: string[] = [];
	private readonly responses: Record<string, string>;
	private readonly completions: string[];

	constructor(fixture: Fixture) {
		this.files = { ...fixture.files };
		this.responses = fixture.responses ?? {};
		this.completions = [...(fixture.completions ?? [])];
	}

	async read_file(path: string) {
		if (!Object.hasOwn(this.files, path)) {
			throw new HostError("FileNotFoundError", path);
		}
		return this.files[path];
	}

	async write_file(path: string, content: string) {
		this.files[path] = content;
		return null;
	}

	async fetch(url: string) {
		if (!Object.hasOwn(this.responses, url)) {
			throw new HostError("ConnectionError", `no response for ${url}`);
		}
		return this.responses[url];
	}

	async list() {
		return { ...this.files };
	}

	async complete(prompt: string) {
		this.prompts.push(prompt);
		const reply = this.completions.shift();
		if (reply === undefined) {
			throw new HostError("RuntimeError", "no completion left");
		}
		return reply;
	}
}

/** Host functions on the backend for the session's app `app`: its files in the session, fetch and complete. */
export class SessionHost implements Host {
	constructor(
		private readonly backend: Backend,
		private readonly session: string,
		private readonly app: string,
	) {}

	async read_file(path: string) {
		const content = await failing(() =>
			this.backend.readFile(this.session, this.app, path),
		);
		if (content === undefined) throw new HostError("FileNotFoundError", path);
		return content;
	}

	async write_file(path: string, content: string) {
		await failing(() =>
			this.backend.writeFile(this.session, this.app, path, content),
		);
		return null;
	}

	fetch(url: string) {
		return failing(() =>
			this.backend.hostCall(
				this.session,
				"fetch",
				{ app_id: this.app, url },
				"body",
			),
		);
	}

	complete(prompt: string) {
		return failing(() =>
			this.backend.hostCall(
				this.session,
				"complete",
				{ app_id: this.app, prompt },
				"reply",
			),
		);
	}

	list() {
		return failing(() => this.backend.listFiles(this.session, this.app));
	}
}

/** The call's result, or the error the backend named, else an OSError naming why the call failed. */
async function failing<T>(call: () => Promise<T>): Promise<T> {
	try {
		return await call();
	} catch (error) {
		const type = error instanceof HostCallFailed ? error.type : "OSError";
		throw new HostError(type, (error as Error).message);
	}
}

/** Each host function's parameters, by name. */
export const PARAMETERS: Record<HostName, string[]> = {
	read_file: ["path"],
	write_file: ["path", "content"],
	list_files: [],
	fetch: ["url"],
	complete: ["prompt"],
};

/** The OS calls an app's file access comes down to, open() included. */
export const FILE_CALLS = new Set([
	"open",
	"Path.read_text",
	"Path.write_text",
	"Path.append_text",
	"Path.iterdir",
	"Path.exists",
	"Path.is_file",
	"Path.is_dir",
]);

const FILES = "/files";

/** Whether an OS call works on a path, and so goes to the app's files. */
export function onAPath(name: string): boolean {
	return name === "open" || name.startsWith("Path.");
}

/** Bounds one host call in time. */
export type Bound = <T>(call: Promise<T>) => Promise<T>;

/** One run's answers to the OS calls on a path, those outside FILE_CALLS refused, each host call it makes within `bound`. */
export type FileCalls = (
	name: string,
	args: unknown[],
	bound: Bound,
) => Promise<unknown>;

/** The host functions as the sandbox calls them, with positional and keyword arguments, and the app's files for a run. */
export type Calls = Record<
	HostName,
	(args: unknown[], kwargs: Record<string, unknown>) => Promise<unknown>
> & { files(): FileCalls };

/**
 * The host as the app's grants allow it. A function not granted is not
 * defined, whatever its arguments, a fetch outside the granted origins is
 * refused, and each refusal goes to `refused`. Arguments bind as Python binds
 * them. A read of a name with no file gets the app's starting file.
 */
export function granted(app: App, host: Host, refused: string[] = []): Calls {
	const { files = false, fetch = [], complete = false } = app.grants ?? {};
	const starting = app.files ?? {};
	const callable =
		(
			name: HostName,
			allowed: boolean,
			run: (bound: string[]) => Promise<unknown>,
		) =>
		async (args: unknown[], kwargs: Record<string, unknown>) => {
			if (!allowed) {
				refused.push(`${name}: not granted`);
				throw new HostError("NameError", `name '${name}' is not defined`);
			}
			return run(argumentsOf(name, args, kwargs) as string[]);
		};
	return {
		read_file: callable("read_file", files, async ([path]) => {
			try {
				return await host.read_file(path);
			} catch (error) {
				const missing =
					error instanceof HostError && error.name === "FileNotFoundError";
				if (missing && Object.hasOwn(starting, path)) return starting[path];
				throw error;
			}
		}),
		write_file: callable("write_file", files, ([path, content]) =>
			host.write_file(path, content),
		),
		list_files: callable("list_files", files, async () =>
			Object.keys({ ...starting, ...(await host.list()) }).sort(),
		),
		fetch: callable("fetch", fetch.length > 0, async ([url]) => {
			const found = origin(String(url));
			if (found === undefined || !fetch.includes(found)) {
				const refusal = `${url}: not an origin the app is granted`;
				refused.push(`fetch ${refusal}`);
				throw new HostError("PermissionError", refusal);
			}
			return host.fetch(url);
		}),
		complete: callable("complete", complete, ([prompt]) =>
			host.complete(prompt),
		),
		files: () => appFiles(files, starting, host, refused),
	};
}

/** A host call's arguments in order, keyword ones placed by name, as Python binds them. */
function argumentsOf(
	name: HostName,
	args: unknown[],
	kwargs: Record<string, unknown>,
): unknown[] {
	const parameters = PARAMETERS[name];
	const bound = [...args];
	for (const [key, value] of Object.entries(kwargs)) {
		const at = parameters.indexOf(key);
		if (at < 0 || at < args.length) {
			throw new HostError(
				"TypeError",
				`${name}() got an unexpected keyword argument '${key}'`,
			);
		}
		bound[at] = value;
	}
	if (bound.length !== parameters.length || bound.includes(undefined)) {
		throw new HostError(
			"TypeError",
			`${name}() takes ${parameters.length} arguments: ${parameters.join(", ")}`,
		);
	}
	return bound;
}

/**
 * The app's files in /files for one run, as its grant allows, as host.py's
 * Host.os. Each file is read from the host at most once, and the run keeps
 * what it read and what the host has written.
 */
function appFiles(
	granted: boolean,
	starting: Record<string, string>,
	host: Host,
	refused: string[],
): FileCalls {
	const known = new Map<string, string | undefined>();
	const stored = async (file: string, bound: Bound) => {
		if (!known.has(file)) {
			let text: string | undefined;
			try {
				text = await bound(host.read_file(file));
			} catch (error) {
				if (
					!(error instanceof HostError && error.name === "FileNotFoundError")
				) {
					throw error;
				}
				text = Object.hasOwn(starting, file) ? starting[file] : undefined;
			}
			known.set(file, text);
		}
		return known.get(file);
	};
	const store = async (file: string, text: string, bound: Bound) => {
		await bound(host.write_file(file, text));
		known.set(file, text);
	};
	return async (name, args, bound) => {
		const path = String(args[0]);
		const denied = new HostError(
			"PermissionError",
			`Permission denied: '${path}'`,
		);
		if (!granted) {
			refused.push("files: not granted");
			throw denied;
		}
		if (!FILE_CALLS.has(name)) throw denied;
		if (path === FILES && (name === "Path.exists" || name === "Path.is_dir")) {
			return true;
		}
		if (path === FILES && name === "Path.is_file") return false;
		if (path === FILES && name === "Path.iterdir") {
			const written = await bound(host.list());
			return Object.keys({ ...starting, ...written })
				.sort()
				.map((file) => `${FILES}/${file}`);
		}
		const file = path.slice(FILES.length + 1);
		if (!path.startsWith(`${FILES}/`) || !FILE_NAME.test(file)) {
			refused.push(`files: ${path} is not an app file`);
			throw denied;
		}
		if (name === "Path.iterdir") {
			throw new HostError("NotADirectoryError", path);
		}
		if (name === "Path.is_dir") return false;
		if (name === "Path.write_text") {
			const added = String(args[1]);
			await store(file, added, bound);
			return [...added].length;
		}
		const mode = String(args[1]);
		if (name === "open" && !["r", "w", "a"].includes(mode)) throw denied;
		if (name === "open" && mode === "w") {
			await store(file, "", bound);
			return new MontyFileHandle(path, mode);
		}
		// The calls left need the file's text.
		const missing = new HostError("FileNotFoundError", path);
		const text = await stored(file, bound);
		if (name === "Path.exists" || name === "Path.is_file") {
			return text !== undefined;
		}
		if (name === "Path.read_text") {
			if (text === undefined) throw missing;
			return text;
		}
		if (name === "Path.append_text") {
			const added = String(args[1]);
			await store(file, (text ?? "") + added, bound);
			return [...added].length;
		}
		if (mode === "r" && text === undefined) throw missing;
		if (mode === "a") await store(file, text ?? "", bound);
		return new MontyFileHandle(path, mode);
	};
}
