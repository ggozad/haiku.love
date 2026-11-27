import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, test } from "vitest";
import type { App } from "./app";
import { granted, HostError, LocalHost, MAX_BODY, type Store } from "./host";

/** A Storage stand-in, which refuses writes once `full`. */
class Memory implements Store {
	readonly items = new Map<string, string>();
	full = false;
	getItem(key: string) {
		return this.items.get(key) ?? null;
	}
	setItem(key: string, value: string) {
		if (this.full) throw new Error("the quota has been exceeded");
		this.items.set(key, value);
	}
	removeItem(key: string) {
		this.items.delete(key);
	}
}

const KEY = "haiku.love:/app/:files";
const as = <T>(call: Promise<T>) => call;

async function raised(call: Promise<unknown>): Promise<HostError> {
	const error = await call.then(
		() => undefined,
		(error: unknown) => error,
	);
	expect(error).toBeInstanceOf(HostError);
	return error as HostError;
}

describe("LocalHost's files", () => {
	test("are kept in the storage under its key", async () => {
		const storage = new Memory();
		const host = new LocalHost(storage, KEY);

		await host.write_file("a.txt", "one");

		expect(JSON.parse(storage.getItem(KEY) ?? "")).toEqual({ "a.txt": "one" });
		expect(await new LocalHost(storage, KEY).read_file("a.txt")).toBe("one");
		expect(await host.list()).toEqual({ "a.txt": "one" });
	});

	test("answer an app's file calls, its starting files under the written ones", async () => {
		const storage = new Memory();
		const app: App = {
			data: {},
			components: [],
			handlers: {},
			grants: { files: true },
			files: { "a.txt": "start", "b.txt": "start" },
		};
		const files = granted(app, new LocalHost(storage, KEY)).files();

		await files("Path.append_text", ["/files/a.txt", "+"], as);
		await files("Path.write_text", ["/files/c.txt", "new"], as);

		expect(await files("Path.read_text", ["/files/a.txt"], as)).toBe("start+");
		expect(await files("Path.iterdir", ["/files"], as)).toEqual([
			"/files/a.txt",
			"/files/b.txt",
			"/files/c.txt",
		]);
		expect(JSON.parse(storage.getItem(KEY) ?? "")).toEqual({
			"a.txt": "start+",
			"c.txt": "new",
		});
	});

	test("raise FileNotFoundError for a missing file", async () => {
		const error = await raised(new LocalHost(new Memory(), KEY).read_file("a"));

		expect([error.name, error.message]).toEqual(["FileNotFoundError", "a"]);
	});

	test.each([
		["not JSON", "{"],
		["not an object", "[]"],
		["null", "null"],
		["not an object of strings", '{"a.txt": 1}'],
	])("read as none when what is stored is %s", async (_, stored) => {
		const storage = new Memory();
		storage.setItem(KEY, stored);

		expect(await new LocalHost(storage, KEY).list()).toEqual({});
	});

	test("read as none when the storage refuses a read", async () => {
		const storage = new Memory();
		storage.getItem = () => {
			throw new Error("denied");
		};

		expect(await new LocalHost(storage, KEY).list()).toEqual({});
	});

	test("raise an OSError when the storage is full", async () => {
		const storage = new Memory();
		storage.full = true;

		const error = await raised(
			new LocalHost(storage, KEY).write_file("a.txt", "one"),
		);

		expect([error.name, error.message]).toEqual([
			"OSError",
			"a.txt could not be stored: the quota has been exceeded",
		]);
	});
});

test("LocalHost has no model", async () => {
	const error = await raised(new LocalHost(new Memory(), KEY).complete("hi"));

	expect([error.name, error.message]).toEqual([
		"RuntimeError",
		"complete is not available in an exported app",
	]);
});

describe("LocalHost's fetch", () => {
	let server: Server;
	// What the endless response has sent.
	let sent = 0;
	let base: string;

	beforeAll(async () => {
		server = createServer((request, response) => {
			const routes: Record<string, () => void> = {
				"/text": () => {
					response.setHeader("content-type", "text/plain; charset=utf-8");
					response.end("héllo");
				},
				"/json": () => {
					response.setHeader("content-type", "application/json");
					response.end('{"a": 1}');
				},
				"/missing": () => {
					response.statusCode = 404;
					response.setHeader("content-type", "text/plain");
					response.end("no");
				},
				"/image": () => {
					response.setHeader("content-type", "image/png");
					response.end("png");
				},
				"/untyped": () => response.end("what"),
				"/empty": () => {
					response.statusCode = 204;
					response.setHeader("content-type", "text/plain");
					response.end();
				},
				"/latin": () => {
					response.setHeader("content-type", "text/plain; charset=iso-8859-1");
					response.end(Buffer.from([0x63, 0x61, 0x66, 0xe9]));
				},
				"/dropped": () => {
					response.setHeader("content-type", "text/plain");
					response.setHeader("content-length", "100");
					response.write("partial", () => response.destroy());
				},
				"/quoted": () => {
					response.setHeader(
						"content-type",
						'text/plain; charset="iso-8859-1"',
					);
					response.end(Buffer.from([0x63, 0x61, 0x66, 0xe9]));
				},
				"/unknown": () => {
					response.setHeader("content-type", "text/plain; charset=klingon");
					response.end("plain");
				},
				"/endless": () => {
					response.setHeader("content-type", "text/plain");
					const chunk = "x".repeat(64 * 1024);
					const more = () => {
						sent += chunk.length;
						if (sent > 64 * MAX_BODY) response.end();
						else response.write(chunk, (error) => error || more());
					};
					more();
				},
				"/large": () => {
					response.setHeader("content-type", "text/plain");
					response.end("x".repeat(MAX_BODY + 1));
				},
				"/redirect": () => {
					response.statusCode = 302;
					response.setHeader("location", "/text");
					response.end();
				},
			};
			routes[request.url ?? ""]();
		});
		await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
		base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
	});

	afterAll(() => new Promise((done) => server.close(done)));

	const host = () => new LocalHost(new Memory(), KEY);

	test.each([
		["/text", "héllo"],
		["/json", '{"a": 1}'],
		["/latin", "café"],
		["/quoted", "café"],
		["/unknown", "plain"],
		["/empty", ""],
	])("gives the body of %s", async (path, body) => {
		expect(await host().fetch(`${base}${path}`)).toBe(body);
	});

	test.each([
		["/missing", "404 Not Found"],
		["/image", "image/png is not text"],
		["/untyped", "no content type is not text"],
		["/large", `the body is over ${MAX_BODY} bytes`],
	])("fails %s as the backend does", async (path, reason) => {
		const error = await raised(host().fetch(`${base}${path}`));

		expect([error.name, error.message]).toEqual([
			"ConnectionError",
			`${base}${path}: ${reason}`,
		]);
	});

	test("stops reading a body once it is over the most", async () => {
		const error = await raised(host().fetch(`${base}/endless`));

		expect(error.message).toBe(
			`${base}/endless: the body is over ${MAX_BODY} bytes`,
		);
		await new Promise((done) => setTimeout(done, 200));
		expect(sent).toBeLessThan(8 * MAX_BODY);
	});

	test("fails with a ConnectionError when the body breaks off", async () => {
		const error = await raised(host().fetch(`${base}/dropped`));

		expect(error.name).toBe("ConnectionError");
		expect(error.message).toMatch(
			new RegExp(`^${base}/dropped could not be reached: `),
		);
	});

	test("refuses a redirect", async () => {
		const error = await raised(host().fetch(`${base}/redirect`));

		expect(error.name).toBe("ConnectionError");
		expect(error.message).toMatch(
			new RegExp(`^${base}/redirect could not be reached: `),
		);
	});
});
