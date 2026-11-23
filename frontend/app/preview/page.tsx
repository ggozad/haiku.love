import { pathToFileURL } from "node:url";
import { Workbench } from "@/components/Workbench";
import { listApps } from "@/lib/apps";

export const metadata = { title: "Preview · haiku.love" };

export default function PreviewPage() {
	// Next runs from frontend/, and the apps live in the repo above it.
	return (
		<div className="p-6">
			<Workbench apps={listApps(pathToFileURL(`${process.cwd()}/../`))} />
		</div>
	);
}
