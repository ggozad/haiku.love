"use client";

import { ChevronRight, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import {
	Collapsible,
	CollapsibleContent,
	CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { activitySummary, callDescription, type Step } from "@/lib/chat";

// One stretch of reasoning and changes: open while it is the live end of a
// running reply, folded to a summary line once it is done.
export function Activity({
	steps,
	results,
	live,
}: {
	steps: Step[];
	results: Map<string, string>;
	live: boolean;
}) {
	const [open, setOpen] = useState(live);
	useEffect(() => setOpen(live), [live]);

	return (
		<Collapsible open={open} onOpenChange={setOpen} className="text-xs">
			<CollapsibleTrigger className="group flex items-center gap-1.5 text-muted-foreground hover:text-foreground">
				<ChevronRight className="size-3.5 transition-transform group-data-[state=open]:rotate-90" />
				{live && <Loader2 className="size-3.5 animate-spin" />}
				{activitySummary(steps)}
			</CollapsibleTrigger>
			<CollapsibleContent className="mt-2 flex flex-col gap-2 border-l-2 pl-3">
				{steps.map((step) =>
					step.kind === "reasoning" ? (
						<p
							key={step.id}
							className="whitespace-pre-wrap text-muted-foreground"
						>
							{step.content}
						</p>
					) : (
						<div key={step.call.id} className="space-y-1">
							<p className="whitespace-pre-wrap">
								{callDescription(step.call)}
							</p>
							<p className="text-muted-foreground">
								{results.get(step.call.id) ?? "Building…"}
							</p>
						</div>
					),
				)}
			</CollapsibleContent>
		</Collapsible>
	);
}
