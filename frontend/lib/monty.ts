"use client";

import { Monty } from "@pydantic/monty/wasm";
import { useEffect, useState } from "react";

/** A Monty pool for the page, undefined until it starts. Created in the browser only. */
export function useMonty(): Monty | undefined {
	const [pool, setPool] = useState<Monty>();

	useEffect(() => {
		const created = Monty.create();
		created.then(setPool);
		return () => {
			created.then((sandbox) => sandbox.close());
		};
	}, []);

	return pool;
}
