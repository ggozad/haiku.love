"use client";

import { ChevronDown, Download, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogTitle,
} from "@/components/ui/dialog";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import type { Backend, SessionSummary } from "@/lib/backend";

export function SessionMenu({
	backend,
	sessionId,
	title,
	hasApp,
	running,
	onSessionChange,
	onRenamed,
	onError,
}: {
	backend: Backend;
	sessionId: string;
	title: string;
	hasApp: boolean;
	running: boolean;
	onSessionChange: (id: string) => void;
	onRenamed: (title: string) => void;
	onError: (message: string) => void;
}) {
	const [sessions, setSessions] = useState<SessionSummary[]>([]);
	const [renaming, setRenaming] = useState<string | null>(null);
	const [deleting, setDeleting] = useState(false);

	const act = (action: () => Promise<void>) => () => {
		action().catch((error: Error) => onError(error.message));
	};

	return (
		<>
			<DropdownMenu
				onOpenChange={(open) => {
					if (open) act(async () => setSessions(await backend.list()))();
				}}
			>
				<DropdownMenuTrigger asChild>
					<Button variant="ghost" size="sm" className="max-w-64">
						<span className="truncate">{title}</span>
						<ChevronDown />
					</Button>
				</DropdownMenuTrigger>
				<DropdownMenuContent className="w-72">
					<DropdownMenuItem
						disabled={running}
						onSelect={act(async () =>
							onSessionChange((await backend.create()).id),
						)}
					>
						<Plus />
						New session
					</DropdownMenuItem>
					<DropdownMenuItem
						disabled={running}
						onSelect={() => setRenaming(title)}
					>
						<Pencil />
						Rename
					</DropdownMenuItem>
					{hasApp && (
						<DropdownMenuItem asChild>
							<a href={backend.appUrl(sessionId)} download="app.json">
								<Download />
								Download the app
							</a>
						</DropdownMenuItem>
					)}
					<DropdownMenuItem
						disabled={running}
						onSelect={() => setDeleting(true)}
						className="text-destructive"
					>
						<Trash2 />
						Delete this session
					</DropdownMenuItem>
					<DropdownMenuSeparator />
					<DropdownMenuLabel>Sessions</DropdownMenuLabel>
					{sessions.map((session) => (
						<DropdownMenuItem
							key={session.id}
							disabled={running}
							onSelect={() => onSessionChange(session.id)}
						>
							<span className="truncate">{session.title}</span>
						</DropdownMenuItem>
					))}
				</DropdownMenuContent>
			</DropdownMenu>
			<Dialog
				open={renaming !== null}
				onOpenChange={(open) => !open && setRenaming(null)}
			>
				<DialogContent aria-describedby={undefined}>
					<form
						className="space-y-4"
						onSubmit={(event) => {
							event.preventDefault();
							const name = (renaming as string).trim();
							setRenaming(null);
							act(async () => {
								await backend.rename(sessionId, name);
								onRenamed(name);
							})();
						}}
					>
						<DialogTitle>Rename session</DialogTitle>
						<Input
							value={renaming ?? ""}
							onChange={(event) => setRenaming(event.target.value)}
							aria-label="Session title"
						/>
						<DialogFooter>
							<Button type="submit" disabled={!renaming?.trim()}>
								Save
							</Button>
						</DialogFooter>
					</form>
				</DialogContent>
			</Dialog>
			<Dialog open={deleting} onOpenChange={setDeleting}>
				<DialogContent>
					<DialogTitle>Delete this session?</DialogTitle>
					<DialogDescription>
						“{title}”, its conversation and its app are deleted for good.
					</DialogDescription>
					<DialogFooter>
						<Button variant="outline" onClick={() => setDeleting(false)}>
							Keep it
						</Button>
						<Button
							variant="destructive"
							onClick={() => {
								setDeleting(false);
								act(async () => {
									await backend.delete(sessionId);
									const [next] = await backend.list();
									onSessionChange(next ? next.id : (await backend.create()).id);
								})();
							}}
						>
							Delete the session
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
		</>
	);
}
