"use client";

import type { Message } from "@ag-ui/client";
import { ArrowDown, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { segments, textOf, toolResults } from "@/lib/chat";
import { Activity } from "./Activity";
import { Markdown } from "./Markdown";

export function MessageList({
	messages,
	running,
}: {
	messages: Message[];
	running: boolean;
}) {
	const bottom = useRef<HTMLDivElement>(null);
	const region = useRef<HTMLDivElement>(null);
	// Whether the reader is at the bottom, so a growing reply is followed.
	const [following, setFollowing] = useState(true);
	const results = toolResults(messages);
	const parts = segments(messages);
	const size = JSON.stringify(messages).length;
	const lastRole = messages.at(-1)?.role;

	const jump = () => {
		bottom.current?.scrollIntoView({ block: "end" });
		setFollowing(true);
	};

	// A message the reader sends brings them back to the bottom.
	// biome-ignore lint/correctness/useExhaustiveDependencies: a new message decides
	useEffect(() => {
		if (lastRole === "user") jump();
	}, [messages.length]);

	// biome-ignore lint/correctness/useExhaustiveDependencies: follow the conversation as it grows
	useEffect(() => {
		if (following) bottom.current?.scrollIntoView({ block: "end" });
	}, [size, running]);

	return (
		<div
			ref={region}
			role="log"
			className="relative min-h-0 flex-1 overflow-y-auto"
			onScroll={() => {
				const el = region.current as HTMLDivElement;
				setFollowing(el.scrollHeight - el.scrollTop - el.clientHeight < 64);
			}}
		>
			<div className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-6">
				{messages.length === 0 && (
					<p className="py-24 text-center text-muted-foreground">
						Describe the app you want.
					</p>
				)}
				{parts.map((part, position) => {
					if (part.kind === "activity") {
						return (
							<Activity
								key={part.key}
								steps={part.steps}
								results={results}
								live={running && position === parts.length - 1}
							/>
						);
					}
					const { message } = part;
					if (message.role === "user") {
						return (
							<div
								key={message.id}
								className="max-w-[85%] self-end whitespace-pre-wrap rounded-2xl bg-muted px-4 py-2 text-sm"
							>
								{textOf(message)}
							</div>
						);
					}
					return <Markdown key={message.id}>{textOf(message)}</Markdown>;
				})}
				{running && parts.at(-1)?.kind !== "activity" && (
					<Loader2
						aria-label="Working"
						className="size-4 animate-spin text-muted-foreground"
					/>
				)}
				<div ref={bottom} />
			</div>
			{!following && (
				<div className="pointer-events-none sticky bottom-3 flex justify-center">
					<Button
						size="sm"
						variant="outline"
						className="pointer-events-auto shadow"
						onClick={jump}
					>
						<ArrowDown />
						Jump to latest
					</Button>
				</div>
			)}
		</div>
	);
}
