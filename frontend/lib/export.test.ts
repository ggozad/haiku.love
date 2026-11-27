import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { strFromU8, unzipSync } from "fflate";
import { beforeAll, expect, test } from "vitest";
import { POST } from "@/app/api/export/route";
import type { App } from "./app";
import { exported } from "./export";

const APP: App = {
	data: { count: 0 },
	components: [{ id: "root", component: "Text", text: "Hi" }],
	handlers: {},
	grants: { files: true },
};

let player: string;

beforeAll(() => {
	player = mkdtempSync(join(tmpdir(), "player-"));
	mkdirSync(join(player, "assets"));
	writeFileSync(join(player, "index.html"), "<html></html>");
	writeFileSync(join(player, "assets", "main.js"), "run()");
});

test("zips the player with the app as app.json", () => {
	const zip = exported(APP, player);

	expect(zip).toBeInstanceOf(Uint8Array);
	const files = unzipSync(zip as Uint8Array);
	expect(Object.keys(files).sort()).toEqual([
		"app.json",
		"assets/main.js",
		"index.html",
	]);
	expect(JSON.parse(strFromU8(files["app.json"]))).toEqual(APP);
	expect(strFromU8(files["assets/main.js"])).toBe("run()");
});

test.each([
	["not an app", null, ["the app is not an object"]],
	[
		"granted complete",
		{ ...APP, grants: { complete: true } },
		["an app granted complete cannot be exported: a page has no model to call"],
	],
	[
		"granted an origin that is not one",
		{ ...APP, grants: { fetch: ["https://a.example/path"] } },
		[
			"grants: 'https://a.example/path' is not an origin, scheme://host[:port] with http or https and nothing after",
		],
	],
])("refuses an app %s", (_, app, errors) => {
	expect(exported(app, player)).toEqual(errors);
});

test("says the player is not built", () => {
	expect(exported(APP, join(player, "missing"))).toEqual([
		"the player is not built: run pnpm run build",
	]);
});

/** The export route's answer to `body`. */
async function post(body: string) {
	const response = await POST(
		new Request("http://localhost/api/export", { method: "POST", body }),
	);
	return { status: response.status, ...(await response.json()) };
}

test.each([
	[
		"A2UI that does not validate",
		{ ...APP, components: [{ id: "root", component: "Nope" }] },
		/^A2UI: /,
	],
	[
		"an action with no handler",
		{
			...APP,
			components: [
				{
					id: "root",
					component: "Button",
					child: "t",
					action: { event: { name: "go" } },
				},
				{ id: "t", component: "Text", text: "Go" },
			],
		},
		/^action 'go' has no handler$/,
	],
	["a body that is not JSON", "{", /^the app is not an object$/],
])("the route refuses %s", async (_, app, error) => {
	const { status, errors } = await post(
		typeof app === "string" ? app : JSON.stringify(app),
	);

	expect(status).toBe(400);
	expect(errors).toHaveLength(1);
	expect(errors[0]).toMatch(error);
});
