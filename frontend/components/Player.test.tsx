// @vitest-environment jsdom

import { Monty } from "@pydantic/monty/wasm";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, describe, expect, test } from "vitest";
import type { App } from "@/lib/app";
import type { Store } from "@/lib/host";
import { browserStore, Player } from "./Player";

/** A Storage stand-in, which refuses writes while `full`. */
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

const AT = "haiku.love:/app/";

// A counter whose start hook counts the starts in a file.
const COUNTER: App = {
	data: { count: 0, starts: "" },
	components: [
		{ id: "root", component: "Column", children: ["count", "starts", "go"] },
		{ id: "count", component: "Text", text: { "@path": "/count" } },
		{ id: "starts", component: "Text", text: { "@path": "/starts" } },
		{
			id: "go",
			component: "Button",
			child: "go_label",
			action: { event: { name: "go" } },
		},
		{ id: "go_label", component: "Text", text: "Go" },
	],
	handlers: {
		go: "def handle(state, event):\n    return {**state, 'count': state['count'] + 1}\n",
	},
	hooks: {
		start:
			"from pathlib import Path\ndef handle(state, event):\n    Path('/files/starts').append_text('s')\n    return {**state, 'starts': Path('/files/starts').read_text()}\n",
	},
	grants: { files: true },
};

let pool: Monty;

beforeAll(async () => {
	pool = await Monty.create({ maxProcesses: 2 });
});

afterAll(async () => {
	await pool.close();
});

afterEach(cleanup);

const stored = (store: Memory, key: string) =>
	JSON.parse(store.getItem(`${AT}:${key}`) ?? "null");

function play(store: Memory, app: unknown = COUNTER) {
	return render(<Player pool={pool} app={app} store={store} at={AT} />);
}

describe("Player", () => {
	test("shows why an app cannot run", async () => {
		play(new Memory(), { data: {} });

		expect(await screen.findByText(/components/)).toBeTruthy();
		expect(screen.queryByRole("button", { name: "Reset" })).toBeNull();
	});

	test("starts a new app from its data and start hook, and keeps each change", async () => {
		const store = new Memory();
		play(store);

		await screen.findByText("s");
		fireEvent.click(screen.getByRole("button", { name: "Go" }));

		await screen.findByText("1");
		expect(stored(store, "data")).toEqual({ count: 1, starts: "s" });
		expect(stored(store, "files")).toEqual({ starts: "s" });
	});

	test("resumes from the kept data without the start hook", async () => {
		const store = new Memory();
		store.setItem(`${AT}:data`, JSON.stringify({ count: 5, starts: "s" }));
		play(store);

		await screen.findByText("5");
		fireEvent.click(screen.getByRole("button", { name: "Go" }));

		await screen.findByText("6");
		expect(store.getItem(`${AT}:files`)).toBeNull();
	});

	test.each([
		["not JSON", "{"],
		["not an object", "[1]"],
		["null", "null"],
	])("starts afresh when the kept data is %s", async (_, kept) => {
		const store = new Memory();
		store.setItem(`${AT}:data`, kept);
		play(store);

		await screen.findByText("s");
		expect(screen.getByText("0")).toBeTruthy();
	});

	test("says the data is not saved when a write fails, and the app goes on", async () => {
		const store = new Memory();
		play(store);
		await screen.findByText("s");
		store.full = true;

		fireEvent.click(screen.getByRole("button", { name: "Go" }));

		await screen.findByText("1");
		expect(
			screen.getByText("Not saved: the quota has been exceeded"),
		).toBeTruthy();
		store.full = false;
		fireEvent.click(screen.getByRole("button", { name: "Go" }));
		await screen.findByText("2");
		expect(screen.queryByText(/Not saved/)).toBeNull();
	});

	test("clears the kept data and files at Reset, and starts afresh", async () => {
		const store = new Memory();
		store.setItem(`${AT}:data`, JSON.stringify({ count: 5, starts: "ss" }));
		store.setItem(`${AT}:files`, JSON.stringify({ starts: "ss" }));
		play(store);
		await screen.findByText("5");

		fireEvent.click(screen.getByRole("button", { name: "Reset" }));

		await screen.findByText("s");
		expect(screen.getByText("0")).toBeTruthy();
		expect(stored(store, "files")).toEqual({ starts: "s" });
		expect(stored(store, "data")).toEqual({ count: 0, starts: "s" });
	});

	test("says the data is not saved when the page may not use storage", async () => {
		const denied = browserStore(() => {
			throw new Error("access is denied");
		});
		render(<Player pool={pool} app={COUNTER} store={denied} at={AT} />);
		await screen.findByText(/hooks.start: OSError/);

		fireEvent.click(screen.getByRole("button", { name: "Reset" }));

		expect(await screen.findByText("Not saved: access is denied")).toBeTruthy();
	});
});

test("says the data is not saved when the kept data cannot be read, and starts afresh", async () => {
	const store = new Memory();
	store.getItem = () => {
		throw new Error("denied");
	};
	play(store);

	expect(await screen.findByText("Not saved: denied")).toBeTruthy();
	expect(screen.getByText("0")).toBeTruthy();
});

describe("browserStore", () => {
	test("is the storage when the page may use it", () => {
		const store = new Memory();

		expect(browserStore(() => store as unknown as Storage)).toBe(store);
	});

	test("refuses every use with the page's error when it may not", () => {
		const denied = new Error("access is denied");
		const store = browserStore(() => {
			throw denied;
		});

		for (const use of [
			() => store.getItem("a"),
			() => store.setItem("a", "b"),
			() => store.removeItem("a"),
		]) {
			expect(use).toThrow(denied);
		}
	});
});
