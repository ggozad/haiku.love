import type { ReactCatalogComponent } from "@a2ui/react";
import { CATALOG } from "@/lib/app";
import { Chart } from "./chart";
import { FileDownload, FileUpload } from "./files";
import { PlacesMap } from "./map";

const OURS = [
	FileUpload,
	FileDownload,
	Chart,
	PlacesMap,
] as ReactCatalogComponent[];

/** The app's catalog with our components rendered in React, under the same id. */
export const RENDERED = CATALOG.withEntries(
	[
		...[...CATALOG.components.values()].filter(
			(component) => !OURS.some(({ name }) => name === component.name),
		),
		...OURS,
	] as never,
	[...CATALOG.functions.values()],
);
