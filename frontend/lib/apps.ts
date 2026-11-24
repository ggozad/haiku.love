import { readdirSync, readFileSync } from "node:fs";
import { parse } from "yaml";
import type { App } from "./app";
import type { Fixture } from "./host";

export interface Listed {
	name: string;
	group: "eval" | "test";
	app: App;
	fixture: Fixture;
}

/** The eval cases' reference apps, in case order, and the shared test apps, each with its fixture, read from the repo at `root`. */
export function listApps(root: URL): Listed[] {
	const read = (path: string) =>
		parse(readFileSync(new URL(path, root), "utf8"));
	const cases: { id: string; fixture?: Fixture }[] = read("evals/cases.yaml");
	const evals = cases.map(
		({ id, fixture = {} }): Listed => ({
			name: id,
			group: "eval",
			app: read(`evals/reference/${id}.yaml`),
			fixture,
		}),
	);
	const tests = readdirSync(new URL("tests/apps/", root))
		.filter((file) => file.endsWith(".yaml"))
		.sort()
		.map((file): Listed => {
			const { app, fixture = {} } = read(`tests/apps/${file}`);
			return {
				name: file.replace(/\.yaml$/, ""),
				group: "test",
				app,
				fixture,
			};
		});
	return [...evals, ...tests];
}
