"use client";

import type { Monty } from "@pydantic/monty/wasm";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import { type App, type State, validationErrors } from "@/lib/app";
import type { Driver } from "./Preview";

// The renderer's custom elements need a browser, so the server never loads them.
const Preview = dynamic(() => import("./Preview").then((m) => m.Preview), {
	ssr: false,
});

interface Opened {
	key: number;
	app: App;
	grants: string[] | null;
	/** Who the app is to its session, and the data it starts from. */
	live?: Live;
}

export interface Live {
	id: string;
	data?: State;
}

export interface Opening {
	errors: string[];
	opened: Opened | undefined;
	/** Validates the app and opens it, unless a later open or refusal came first. */
	open(
		pool: Monty,
		app: unknown,
		grants: string[] | null,
		live?: Live,
	): Promise<void>;
	/** Shows the errors in place of any app. */
	refuse(errors: string[]): void;
	/** Removes the app and its errors, and drops any open still validating. */
	clear(): void;
}

export function useOpening(): Opening {
	const [errors, setErrors] = useState<string[]>([]);
	const [opened, setOpened] = useState<Opened>();
	// Each open takes the next number, and only the latest one lands. Unmounting ends them all.
	const opens = useRef(0);

	useEffect(
		() => () => {
			opens.current += 1;
		},
		[],
	);

	async function open(
		pool: Monty,
		app: unknown,
		grants: string[] | null,
		live?: Live,
	) {
		const key = ++opens.current;
		let found: string[];
		try {
			found = await validationErrors(pool, app);
		} catch (error) {
			found = [(error as Error).message];
		}
		if (key !== opens.current) return;
		setErrors(found);
		setOpened(
			found.length > 0 ? undefined : { key, app: app as App, grants, live },
		);
	}

	function refuse(errors: string[]) {
		opens.current += 1;
		setErrors(errors);
		setOpened(undefined);
	}

	return { errors, opened, open, refuse, clear: () => refuse([]) };
}

/**
 * Why the app cannot open, or its preview. `folded` folds the preview's data
 * and Reset away. An app opened with a live id reports its data changes,
 * presses and driver under that id.
 */
export function AppPane({
	opening,
	pool,
	folded = false,
	onChange,
	onPress,
	onDriver,
}: {
	opening: Opening;
	pool: Monty;
	folded?: boolean;
	onChange?: (id: string, data: State) => void;
	onPress?: (id: string, action: string, context: State) => void;
	onDriver?: (id: string, driver: Driver | undefined) => void;
}) {
	const live = opening.opened?.live;
	return (
		<main>
			{opening.errors.length > 0 && (
				<ul className="space-y-1 text-sm text-red-700">
					{opening.errors.map((error) => (
						<li key={error}>{error}</li>
					))}
				</ul>
			)}
			{opening.opened && (
				<Preview
					key={opening.opened.key}
					app={opening.opened.app}
					grants={opening.opened.grants}
					pool={pool}
					folded={folded}
					start={live?.data}
					onChange={live && ((data) => onChange?.(live.id, data))}
					onPress={
						live && ((action, context) => onPress?.(live.id, action, context))
					}
					onDriver={live && ((driver) => onDriver?.(live.id, driver))}
				/>
			)}
		</main>
	);
}
