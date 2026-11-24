import { readdirSync, readFileSync } from "node:fs";
import { parse } from "yaml";
import type { App } from "./app";

export interface Listed {
	name: string;
	group: "eval" | "test";
	app: App;
}

/** The eval cases' reference apps, in case order, and the shared test apps, read from the repo at `root`. */
export function listApps(root: URL): Listed[] {
	const read = (path: string) =>
		parse(readFileSync(new URL(path, root), "utf8"));
	const cases: { id: string }[] = read("evals/cases.yaml");
	const evals = cases.map(
		({ id }): Listed => ({
			name: id,
			group: "eval",
			app: read(`evals/reference/${id}.yaml`),
		}),
	);
	const tests = readdirSync(new URL("tests/apps/", root))
		.filter((file) => file.endsWith(".yaml"))
		.sort()
		.map((file): Listed => {
			const { app } = read(`tests/apps/${file}`);
			return { name: file.replace(/\.yaml$/, ""), group: "test", app };
		});
	return [...evals, ...tests];
}
