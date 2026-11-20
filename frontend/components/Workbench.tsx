"use client";

import { Monty } from "@pydantic/monty/wasm";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import { type App, validationErrors } from "@/lib/app";
import type { Listed } from "@/lib/apps";

// The renderer's custom elements need a browser, so the server never loads them.
const Preview = dynamic(() => import("./Preview").then((m) => m.Preview), {
	ssr: false,
});

interface Opened {
	key: number;
	app: App;
	grants: string[] | null;
}

const GROUPS = [
	["eval", "Eval reference apps"],
	["test", "Test apps"],
] as const;

/** The listed apps and a box for pasting one, and the preview of the app opened. */
export function Workbench({ apps }: { apps: Listed[] }) {
	const [pool, setPool] = useState<Monty>();
	const [pasted, setPasted] = useState("");
	const [errors, setErrors] = useState<string[]>([]);
	const [opened, setOpened] = useState<Opened>();
	// Each open takes the next number, and only the latest one lands.
	const opens = useRef(0);

	useEffect(() => {
		const created = Monty.create();
		created.then(setPool);
		return () => {
			created.then((sandbox) => sandbox.close());
		};
	}, []);

	if (pool === undefined) return <p>Starting the sandbox…</p>;

	async function open(app: unknown, grants: string[] | null) {
		const key = ++opens.current;
		const found = await validationErrors(pool as Monty, app);
		if (key !== opens.current) return;
		setErrors(found);
		setOpened(found.length > 0 ? undefined : { key, app: app as App, grants });
	}

	function openPasted() {
		let app: unknown;
		try {
			app = JSON.parse(pasted);
		} catch (error) {
			opens.current += 1;
			setErrors([`The text is not JSON: ${(error as Error).message}`]);
			setOpened(undefined);
			return;
		}
		open(app, null);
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
											onClick={() => open(listed.app, listed.grants)}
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
			<main>
				{errors.length > 0 && (
					<ul className="space-y-1 text-sm text-red-700">
						{errors.map((error) => (
							<li key={error}>{error}</li>
						))}
					</ul>
				)}
				{opened && (
					<Preview
						key={opened.key}
						app={opened.app}
						grants={opened.grants}
						pool={pool}
					/>
				)}
			</main>
		</div>
	);
}
