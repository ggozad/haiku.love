import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, test, vi } from "vitest";
import { backendUrl, proxy } from "./proxy";

interface Seen {
	method: string;
	url: string;
	headers: IncomingMessage["headers"];
	body: string;
}

const servers: Server[] = [];

/** A backend that records each request and answers it with `answer`. */
async function upstream(
	answer: (
		response: import("node:http").ServerResponse,
		seen: Seen,
	) => void | Promise<void>,
): Promise<{ base: string; seen: Seen[] }> {
	const seen: Seen[] = [];
	const server = createServer((request, response) => {
		let body = "";
		request.on("data", (chunk) => {
			body += chunk;
		});
		request.on("end", () => {
			const one = {
				method: request.method ?? "",
				url: request.url ?? "",
				headers: request.headers,
				body,
			};
			seen.push(one);
			answer(response, one);
		});
	});
	servers.push(server);
	await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
	const { port } = server.address() as AddressInfo;
	return { base: `http://127.0.0.1:${port}/`, seen };
}

afterEach(async () => {
	vi.unstubAllEnvs();
	const closing = servers.splice(0);
	for (const server of closing) server.closeAllConnections();
	await Promise.all(
		closing.map((server) => new Promise((resolve) => server.close(resolve))),
	);
});

describe("proxy", () => {
	test("forwards the method, path, query and body, and the answer back", async () => {
		const { base, seen } = await upstream((response) => {
			response.writeHead(201, {
				"content-type": "application/json",
				"x-kept": "1",
			});
			response.end('{"ok":true}');
		});
		const request = new Request("http://app/api/backend/a%20b/c?q=1", {
			method: "POST",
			body: "payload",
			headers: { host: "app", "content-type": "text/plain" },
		});

		const response = await proxy(request, base, ["api", "a b"]);

		expect(seen[0]).toMatchObject({
			method: "POST",
			url: "/api/a%20b?q=1",
			body: "payload",
		});
		expect(seen[0].headers.host).not.toBe("app");
		expect(response.status).toBe(201);
		expect(response.headers.get("x-kept")).toBe("1");
		expect(await response.json()).toEqual({ ok: true });
	});

	test("streams an answer as it arrives", async () => {
		let finish = () => {};
		const { base } = await upstream((response) => {
			response.writeHead(200, { "content-type": "text/event-stream" });
			response.write("data: first\n\n");
			finish = () => response.end("data: last\n\n");
		});

		const response = await proxy(
			new Request("http://app/api/backend/v1/chat/stream"),
			base,
			["v1", "chat", "stream"],
		);
		const reader = (response.body as ReadableStream<Uint8Array>).getReader();
		const first = new TextDecoder().decode((await reader.read()).value);
		finish();

		expect(first).toBe("data: first\n\n");
		let rest = "";
		for (
			let chunk = await reader.read();
			!chunk.done;
			chunk = await reader.read()
		)
			rest += new TextDecoder().decode(chunk.value);
		expect(rest).toBe("data: last\n\n");
	});

	test("answers 502 when the backend is unreachable", async () => {
		const response = await proxy(
			new Request("http://app/api/backend/api/sessions"),
			"http://127.0.0.1:1",
			["api", "sessions"],
		);

		expect(response.status).toBe(502);
		expect((await response.json()).error).toMatch(/unreachable/);
	});

	test("answers 499 when the browser left before the backend answered", async () => {
		const { base } = await upstream(() => {});
		const leaving = new AbortController();
		const pending = proxy(
			new Request("http://app/api/backend/api/sessions", {
				signal: leaving.signal,
			}),
			base,
			["api", "sessions"],
		);

		leaving.abort();

		expect((await pending).status).toBe(499);
	});
});

describe("backendUrl", () => {
	test("is HAIKU_LOVE_BACKEND_URL, or the local server", () => {
		vi.stubEnv("HAIKU_LOVE_BACKEND_URL", "");
		expect(backendUrl()).toBe("http://127.0.0.1:8000");

		vi.stubEnv("HAIKU_LOVE_BACKEND_URL", "http://backend:8000");
		expect(backendUrl()).toBe("http://backend:8000");
	});
});
