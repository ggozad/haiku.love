"use client";

import {
	createComponentImplementation,
	type ReactCatalogComponent,
} from "@a2ui/react";
import { createContext, useContext, useId } from "react";
import { CATALOG, FileDownloadApi, FileUploadApi } from "@/lib/app";

/** What the file components do in the preview that renders them. */
export interface Files {
	/** Stores the user's file, then sends the upload under the name it is stored under. */
	upload(file: File, send: (name: string) => Promise<void>): Promise<void>;
	/** Saves the app's file `name` to the user's computer. */
	download(name: string): Promise<void>;
}

/** Provided by the preview, the only place the file components render. */
export const FilesContext = createContext<Files>(undefined as never);

const FileUpload = createComponentImplementation(FileUploadApi, ({ props }) => {
	const files = useContext(FilesContext);
	const id = useId();
	return (
		<div>
			<label htmlFor={id} className="rounded border px-3 py-1">
				{props.label}
			</label>
			<input
				id={id}
				type="file"
				className="sr-only"
				onChange={async (event) => {
					const file = event.target.files?.[0];
					event.target.value = "";
					if (file === undefined) return;
					await files.upload(file, async (name) => {
						props.setValue?.(name);
						await props.action?.();
					});
				}}
			/>
		</div>
	);
});

const FileDownload = createComponentImplementation(
	FileDownloadApi,
	({ props }) => {
		const files = useContext(FilesContext);
		return (
			<button
				type="button"
				className="rounded border px-3 py-1"
				onClick={() => files.download(String(props.file))}
			>
				{props.label}
			</button>
		);
	},
);

/** The app's catalog with the file components rendered in React, under the same id. */
export const RENDERED = CATALOG.withEntries(
	[
		...[...CATALOG.components.values()].filter(
			(component) =>
				![FileUploadApi.name, FileDownloadApi.name].includes(component.name),
		),
		FileUpload,
		FileDownload,
	] as ReactCatalogComponent[] as never,
	[...CATALOG.functions.values()],
);
