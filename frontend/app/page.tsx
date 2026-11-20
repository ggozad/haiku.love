"use client";

import { Monty } from "@pydantic/monty/wasm";
import { useRef, useState } from "react";
import { act, type State } from "@/lib/runtime";

const COUNTER = {
	data: { count: 0 },
	components: [],
	handlers: {
		increment:
			"def handle(state, event):\n    return {**state, 'count': state['count'] + 1}\n",
	},
};

export default function Home() {
	const [state, setState] = useState<State>(COUNTER.data);
	const pool = useRef<Promise<Monty>>(null);

	async function increment() {
		pool.current ??= Monty.create({ maxProcesses: 1 });
		const result = await act(
			await pool.current,
			COUNTER,
			state,
			"increment",
			{},
		);
		setState("kind" in result ? { failed: result } : result);
	}

	return (
		<main className="space-y-4">
			<button
				type="button"
				className="rounded border px-3 py-1"
				onClick={increment}
			>
				Increment
			</button>
			<pre data-testid="state">{JSON.stringify(state)}</pre>
		</main>
	);
}
