"use client";

import { useState } from "react";
import type { Listed } from "@/lib/apps";
import { FixtureHost } from "@/lib/host";
import { useMonty } from "@/lib/monty";
import { AppPane, useOpening } from "./AppPane";

const GROUPS = [
	["eval", "Eval reference apps"],
	["test", "Test apps"],
] as const;

/** The listed apps and a box for pasting one, and the preview of the app opened: a listed app's host answers from its fixture. */
export function Workbench({ apps }: { apps: Listed[] }) {
	const pool = useMonty();
	const [pasted, setPasted] = useState("");
	const opening = useOpening();

	if (pool === undefined) return <p>Starting the sandbox…</p>;
	const sandbox = pool;

	function openPasted() {
		let app: unknown;
		try {
			app = JSON.parse(pasted);
		} catch (error) {
			opening.refuse([`The text is not JSON: ${(error as Error).message}`]);
			return;
		}
		opening.open(sandbox, app);
	}

	return (
		<div className="grid grid-cols-[14rem_1fr] gap-6">
			<nav className="space-y-4 text-sm">
				{GROUPS.map(([group, title]) => (
					<section key={group}>
						<h2 className="mb-1 font-semibold">{title}</h2>
						<ul aria-label={title}>
							{apps
								.filter((listed) => listed.group === group)
								.map((listed) => (
									<li key={listed.name}>
										<button
											type="button"
											className="hover:underline"
											onClick={() =>
												opening.open(
													sandbox,
													listed.app,
													undefined,
													new FixtureHost(listed.fixture),
												)
											}
										>
											{listed.name}
										</button>
									</li>
								))}
						</ul>
					</section>
				))}
				<section className="space-y-2">
					<label className="block font-semibold" htmlFor="pasted">
						App JSON
					</label>
					<textarea
						id="pasted"
						className="h-32 w-full rounded border p-2 font-mono text-xs"
						value={pasted}
						onChange={(event) => setPasted(event.target.value)}
					/>
					<button
						type="button"
						className="rounded border px-3 py-1"
						onClick={openPasted}
					>
						Open
					</button>
				</section>
			</nav>
			<AppPane opening={opening} pool={pool} />
		</div>
	);
}
