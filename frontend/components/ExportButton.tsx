"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { App } from "@/lib/app";

/** Chrome's and Edge's save dialog, missing from TypeScript's DOM types. */
type SaveDialog = (options: {
	suggestedName: string;
	types: { description: string; accept: Record<string, string[]> }[];
}) => Promise<FileSystemFileHandle>;

/** Saves the app as app.zip, a static site that runs it in the browser alone. */
export function ExportButton({ app }: { app: App }) {
	const [exporting, setExporting] = useState(false);
	const [failure, setFailure] = useState<string>();

	async function save() {
		setExporting(true);
		setFailure(undefined);
		try {
			// The dialog opens first: it needs the click's user activation, which expires.
			const showSaveFilePicker = (window as { showSaveFilePicker?: SaveDialog })
				.showSaveFilePicker;
			const file = await showSaveFilePicker?.({
				suggestedName: "app.zip",
				types: [
					{
						description: "Zip archive",
						accept: { "application/zip": [".zip"] },
					},
				],
			});
			const response = await fetch("/api/export", {
				method: "POST",
				headers: { "content-type": "application/json" },
				body: JSON.stringify(app),
			});
			if (!response.ok) {
				setFailure((await response.json()).errors.join("\n"));
				return;
			}
			const blob = await response.blob();
			if (file) {
				const writable = await file.createWritable();
				await writable.write(blob);
				await writable.close();
				return;
			}
			const url = URL.createObjectURL(blob);
			const link = document.createElement("a");
			link.href = url;
			link.download = "app.zip";
			link.click();
			// Safari starts the download after click() returns, and a revoked URL cancels it.
			setTimeout(() => URL.revokeObjectURL(url), 40_000);
		} catch (error) {
			if ((error as Error).name !== "AbortError")
				setFailure((error as Error).message);
		} finally {
			setExporting(false);
		}
	}

	return (
		<div className="space-y-1 text-sm">
			<Button
				variant="outline"
				size="sm"
				disabled={app.grants?.complete || exporting}
				onClick={save}
			>
				Export as a web page
			</Button>
			{app.grants?.complete && (
				<p className="text-muted-foreground">
					An app granted complete cannot be exported: a page has no model to
					call.
				</p>
			)}
			{failure && <p className="whitespace-pre-wrap text-red-700">{failure}</p>}
		</div>
	);
}
