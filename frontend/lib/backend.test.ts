import { afterEach, describe, expect, test, vi } from "vitest";
import { Backend, decoded, HostCallFailed } from "./backend";

describe("decoded", () => {
	test("reads a JSON body", async () => {
		expect(await decoded(Response.json({ a: 1 }))).toEqual({ a: 1 });
	});

	test("names the detail of a failure", async () => {
		const response = Response.json({ detail: "no session" }, { status: 404 });

		await expect(decoded(response)).rejects.toThrow("no session");
	});

	test("names the status of a failure without a detail", async () => {
		const response = Response.json({}, { status: 503, statusText: "Away" });

		await expect(decoded(response)).rejects.toThrow("503 Away");
	});

	test("names the status of a failure that is not JSON", async () => {
		const response = new Response("oops", { status: 502, statusText: "Bad" });

		await expect(decoded(response)).rejects.toThrow("502 Bad");
	});

	test("refuses a success that is not JSON", async () => {
		await expect(decoded(new Response("oops"))).rejects.toThrow(
			"the response is not JSON",
		);
	});
});

describe("hostCall", () => {
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	test("names the status of a failure that is not JSON, as an OSError", async () => {
		vi.stubGlobal(
			"fetch",
			async () =>
				new Response("down", { status: 502, statusText: "Bad Gateway" }),
		);

		const call = new Backend("http://backend").hostCall(
			"s1",
			"fetch",
			{ app_id: "a1", url: "https://a.example" },
			"body",
		);

		const error = await call.catch((failed: unknown) => failed);
		expect(error).toBeInstanceOf(HostCallFailed);
		expect([(error as HostCallFailed).type, (error as Error).message]).toEqual([
			"OSError",
			"502 Bad Gateway",
		]);
	});
});
