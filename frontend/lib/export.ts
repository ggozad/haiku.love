import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { strToU8, zipSync } from "fflate";
import { type App, grantErrors, shapeErrors, surfaceErrors } from "./app";

/**
 * The built player in `player` and the app as app.json, zipped, or why the
 * app cannot be exported: every check of validationErrors() but loading the
 * handlers, which needs Monty. The player loads them when it opens the app.
 */
export function exported(app: unknown, player: string): Uint8Array | string[] {
	const errors = shapeErrors(app);
	if (errors.length > 0) return errors;
	errors.push(...surfaceErrors(app as App), ...grantErrors(app as App));
	if ((app as App).grants?.complete) {
		errors.push(
			"an app granted complete cannot be exported: a page has no model to call",
		);
	}
	if (errors.length > 0) return errors;
	if (!existsSync(player)) {
		return ["the player is not built: run pnpm run build"];
	}
	const files: Record<string, Uint8Array> = {};
	for (const entry of readdirSync(player, {
		recursive: true,
		withFileTypes: true,
	})) {
		if (entry.isFile()) {
			const path = join(entry.parentPath, entry.name);
			files[relative(player, path)] = readFileSync(path);
		}
	}
	files["app.json"] = strToU8(JSON.stringify(app));
	return zipSync(files);
}
