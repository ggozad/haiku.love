import { describe, expect, test } from "vitest";
import { LiveQueue, type LiveWrite } from "./live";

function writer() {
	const writes: LiveWrite[] = [];
	const pending: { resolve: () => void; reject: (e: Error) => void }[] = [];
	const write = (body: LiveWrite) => {
		writes.push(structuredClone(body));
		return new Promise<void>((resolve, reject) =>
			pending.push({ resolve, reject }),
		);
	};
	const settle = async (error?: Error) => {
		const next = pending.shift();
		if (error) next?.reject(error);
		else next?.resolve();
		await new Promise((r) => setTimeout(r, 0));
	};
	return { writes, write, settle };
}

describe("LiveQueue", () => {
	test("writes a change at once", () => {
		const { writes, write } = writer();
		const queue = new LiveQueue(write, () => {});

		queue.change({ count: 1 });

		expect(writes).toEqual([{ data: { count: 1 }, presses: [] }]);
	});

	test("keeps one write in flight and merges what comes meanwhile", async () => {
		const { writes, write, settle } = writer();
		const queue = new LiveQueue(write, () => {});

		queue.change({ count: 1 });
		queue.press("add", { n: 1 });
		queue.change({ count: 2 });
		queue.press("add", { n: 2 });
		queue.change({ count: 3 });
		expect(writes).toHaveLength(1);
		await settle();

		expect(writes).toHaveLength(2);
		expect(writes[1].data).toEqual({ count: 3 });
		expect(writes[1].presses.map((p) => p.context)).toEqual([
			{ n: 1 },
			{ n: 2 },
		]);
	});

	test("gives each press its own id", () => {
		const { writes, write } = writer();
		const queue = new LiveQueue(write, () => {});

		queue.press("add", {});
		const [first] = writes[0].presses;

		expect(first.id).toMatch(/.+/);
		expect(first.action).toBe("add");
	});

	test("keeps a failed write and sends it again with the next change", async () => {
		const { writes, write, settle } = writer();
		const failures: Error[] = [];
		const queue = new LiveQueue(write, (error) => failures.push(error));

		queue.press("add", { n: 1 });
		await settle(new Error("offline"));
		expect(failures.map((e) => e.message)).toEqual(["offline"]);

		queue.change({ count: 2 });

		expect(writes[1].data).toEqual({ count: 2 });
		expect(writes[1].presses.map((p) => p.id)).toEqual([
			writes[0].presses[0].id,
		]);
	});

	test("a failed write keeps the data a newer change has not replaced", async () => {
		const { writes, write, settle } = writer();
		const queue = new LiveQueue(write, () => {});

		queue.change({ count: 1 });
		await settle(new Error("offline"));
		queue.press("add", {});

		expect(writes[1].data).toEqual({ count: 1 });
	});

	test("flush resolves true once everything is written", async () => {
		const { write, settle } = writer();
		const queue = new LiveQueue(write, () => {});
		queue.change({ count: 1 });

		const flushed = queue.flush();
		await settle();

		expect(await flushed).toBe(true);
	});

	test("flush with nothing to write resolves true at once", async () => {
		const { write } = writer();
		const queue = new LiveQueue(write, () => {});

		expect(await queue.flush()).toBe(true);
	});

	test("flush retries a failed write and reports a second failure", async () => {
		const { writes, write, settle } = writer();
		const queue = new LiveQueue(write, () => {});
		queue.press("add", {});
		await settle(new Error("offline"));

		const flushed = queue.flush();
		expect(writes).toHaveLength(2);
		await settle(new Error("still offline"));

		expect(await flushed).toBe(false);
	});

	test("flush waits for a write still in flight and what queued behind it", async () => {
		const { writes, write, settle } = writer();
		const queue = new LiveQueue(write, () => {});
		queue.change({ count: 1 });
		queue.change({ count: 2 });

		const flushed = queue.flush();
		await settle();
		expect(writes).toHaveLength(2);
		await settle();

		expect(await flushed).toBe(true);
	});
});
