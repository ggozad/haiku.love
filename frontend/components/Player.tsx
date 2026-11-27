import type { Monty } from "@pydantic/monty/wasm";
import { useEffect, useState } from "react";
import { type App, type State, validationErrors } from "@/lib/app";
import { LocalHost, type Store, storedObject } from "@/lib/host";
import { Preview } from "./Preview";

/** The page's storage, or a store that refuses every use with the error the page got. */
export function browserStore(storage: () => Storage): Store {
	try {
		return storage();
	} catch (error) {
		const refuse = () => {
			throw error;
		};
		return { getItem: refuse, setItem: refuse, removeItem: refuse };
	}
}

interface Props {
	pool: Monty;
	/** The app, checked before it runs. */
	app: unknown;
	store: Store;
	/** Where in `store` the app keeps its data and files. */
	at: string;
}

/** An exported app on its own: its data and files kept in `store`, resumed where the user left it. */
export function Player({ pool, app, store, at }: Props) {
	const [errors, setErrors] = useState<string[]>();
	const [host] = useState(() => new LocalHost(store, `${at}:files`));
	const [kept] = useState(() => {
		try {
			return { data: storedObject(store, `${at}:data`) };
		} catch (error) {
			return { failure: (error as Error).message };
		}
	});
	const [notSaved, setNotSaved] = useState(kept.failure);

	useEffect(() => {
		validationErrors(pool, app).then(setErrors);
	}, [pool, app]);

	/** Runs a write to `store`, showing why it failed. */
	function saving(write: () => void) {
		try {
			write();
			setNotSaved(undefined);
		} catch (error) {
			setNotSaved((error as Error).message);
		}
	}

	if (errors === undefined) return null;
	if (errors.length > 0) {
		return (
			<ul className="space-y-1 p-4 text-sm text-red-700">
				{errors.map((error) => (
					<li key={error}>{error}</li>
				))}
			</ul>
		);
	}
	return (
		<main className="mx-auto max-w-2xl space-y-3 p-4">
			<Preview
				app={app as App}
				pool={pool}
				host={host}
				start={kept.data as State | undefined}
				onChange={(data) =>
					saving(() => store.setItem(`${at}:data`, JSON.stringify(data)))
				}
				onReset={() =>
					saving(() => {
						store.removeItem(`${at}:data`);
						store.removeItem(`${at}:files`);
					})
				}
			/>
			{notSaved && (
				<p className="text-sm text-red-700">Not saved: {notSaved}</p>
			)}
		</main>
	);
}
