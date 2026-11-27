// @vitest-environment jsdom

import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { strFromU8, unzipSync } from "fflate";
import { afterEach, beforeAll, expect, test, vi } from "vitest";
import type { App } from "@/lib/app";
import { exported } from "@/lib/export";
import { ExportButton } from "./ExportButton";

const APP: App = {
	data: { count: 0 },
	components: [{ id: "root", component: "Text", text: "Hi" }],
	handlers: {},
};

let player: string;

beforeAll(() => {
	player = mkdtempSync(join(tmpdir(), "player-"));
	writeFileSync(join(player, "index.html"), "<html></html>");
});

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

/** Answers POST /api/export as the route does, from the player in `player`. */
function serve() {
	const posted: unknown[] = [];
	vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
		expect([url, init.method]).toEqual(["/api/export", "POST"]);
		const app = JSON.parse(String(init.body));
		posted.push(app);
		const zip = exported(app, player);
		return Array.isArray(zip)
			? Response.json({ errors: zip }, { status: 400 })
			: new Response(zip as Uint8Array<ArrayBuffer>);
	});
	return posted;
}

/** The blobs saved through a link, with the name each was saved under, and the revoked URLs. */
function saves() {
	const saved: { name: string; blob: Blob }[] = [];
	const revoked: string[] = [];
	let blob: Blob;
	vi.stubGlobal("URL", {
		...URL,
		createObjectURL: (created: Blob) => {
			blob = created;
			return "blob:saved";
		},
		revokeObjectURL: (url: string) => {
			revoked.push(url);
		},
	});
	vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
		this: HTMLAnchorElement,
	) {
		saved.push({ name: this.download, blob });
	});
	return Object.assign(saved, { revoked });
}

const button = () =>
	screen.getByRole("button", { name: "Export as a web page" });

test("saves the app and the player as app.zip", async () => {
	const posted = serve();
	const saved = saves();
	render(<ExportButton app={APP} />);

	fireEvent.click(button());

	await waitFor(() => expect(saved).toHaveLength(1));
	expect(posted).toEqual([APP]);
	expect(saved[0].name).toBe("app.zip");
	const files = unzipSync(new Uint8Array(await saved[0].blob.arrayBuffer()));
	expect(Object.keys(files).sort()).toEqual(["app.json", "index.html"]);
	expect(JSON.parse(strFromU8(files["app.json"]))).toEqual(APP);
	expect(button().hasAttribute("disabled")).toBe(false);
});

test("keeps the saved URL while the browser starts the download", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	serve();
	const saved = saves();
	render(<ExportButton app={APP} />);

	fireEvent.click(button());
	await waitFor(() => expect(saved).toHaveLength(1));

	expect(saved.revoked).toEqual([]);
	vi.advanceTimersByTime(60_000);
	expect(saved.revoked).toEqual(["blob:saved"]);
	vi.useRealTimers();
});

test("shows why the app cannot be exported", async () => {
	serve();
	render(
		<ExportButton
			app={{ ...APP, grants: { fetch: ["https://a.example/path"] } }}
		/>,
	);

	fireEvent.click(button());

	expect(await screen.findByText(/is not an origin/)).toBeTruthy();
});

test("shows a request that failed", async () => {
	vi.stubGlobal("fetch", async () => {
		throw new TypeError("Failed to fetch");
	});
	render(<ExportButton app={APP} />);

	fireEvent.click(button());

	expect(await screen.findByText("Failed to fetch")).toBeTruthy();
});

test("is disabled for an app granted complete, and says why", () => {
	render(<ExportButton app={{ ...APP, grants: { complete: true } }} />);

	expect(button().hasAttribute("disabled")).toBe(true);
	expect(
		screen.getByText(
			"An app granted complete cannot be exported: a page has no model to call.",
		),
	).toBeTruthy();
});

/** A save dialog that answers with a file, or with the user's cancel, and the options it was opened with and the blobs written. */
function picker(cancel = false) {
	const opened: unknown[] = [];
	const written: Blob[] = [];
	vi.stubGlobal("showSaveFilePicker", async (options: unknown) => {
		opened.push(options);
		if (cancel)
			throw new DOMException("The user aborted a request.", "AbortError");
		return {
			createWritable: async () => ({
				write: async (blob: Blob) => {
					written.push(blob);
				},
				close: async () => {},
			}),
		};
	});
	return { opened, written };
}

test("saves through the browser's save dialog where it has one", async () => {
	serve();
	const saved = saves();
	const { opened, written } = picker();
	render(<ExportButton app={APP} />);

	fireEvent.click(button());

	await waitFor(() => expect(written).toHaveLength(1));
	expect(opened).toEqual([
		{
			suggestedName: "app.zip",
			types: [
				{ description: "Zip archive", accept: { "application/zip": [".zip"] } },
			],
		},
	]);
	const files = unzipSync(new Uint8Array(await written[0].arrayBuffer()));
	expect(JSON.parse(strFromU8(files["app.json"]))).toEqual(APP);
	expect(saved).toHaveLength(0);
});

test("exports nothing when the user cancels the save dialog", async () => {
	const posted = serve();
	const { opened } = picker(true);
	render(<ExportButton app={APP} />);

	fireEvent.click(button());

	await waitFor(() => expect(button().hasAttribute("disabled")).toBe(false));
	expect(opened).toHaveLength(1);
	expect(posted).toEqual([]);
	expect(screen.queryByText(/aborted/)).toBeNull();
});
