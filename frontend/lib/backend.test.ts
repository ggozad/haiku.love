import { describe, expect, test } from "vitest";
import { decoded } from "./backend";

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
