import type { State } from "./app";

/** A press the user made in the preview, with an id that makes a retried write add it once. */
export interface Press {
	id: string;
	action: string;
	context: State;
}

export interface LiveWrite {
	data?: State;
	presses: Press[];
}

/** The preview's data and the user's presses on their way to the session: one write in flight, what comes meanwhile merged into the next. */
export class LiveQueue {
	private data: State | undefined;
	private presses: Press[] = [];
	private draining: Promise<boolean> | null = null;

	constructor(
		private readonly write: (body: LiveWrite) => Promise<void>,
		private readonly failed: (error: Error) => void,
	) {}

	change(data: State): void {
		this.data = data;
		this.kick();
	}

	press(action: string, context: State): void {
		this.presses.push({ id: crypto.randomUUID(), action, context });
		this.kick();
	}

	/** Writes what waits, a failed write included: whether all of it landed. */
	async flush(): Promise<boolean> {
		if (this.draining) await this.draining;
		return this.kick();
	}

	private kick(): Promise<boolean> {
		this.draining ??= this.drain().finally(() => {
			this.draining = null;
		});
		return this.draining;
	}

	// A failed write stays queued, behind nothing newer, until the next change or flush.
	private async drain(): Promise<boolean> {
		while (this.data !== undefined || this.presses.length > 0) {
			const body: LiveWrite = { presses: this.presses };
			if (this.data !== undefined) body.data = this.data;
			this.data = undefined;
			this.presses = [];
			try {
				await this.write(body);
			} catch (error) {
				this.data ??= body.data;
				this.presses = [...body.presses, ...this.presses];
				this.failed(error as Error);
				return false;
			}
		}
		return true;
	}
}
