"use client";

import { Dialog as DialogPrimitive } from "radix-ui";
import type * as React from "react";

export const Dialog = DialogPrimitive.Root;

export function DialogContent({
	children,
	...props
}: React.ComponentProps<typeof DialogPrimitive.Content>) {
	return (
		<DialogPrimitive.Portal>
			<DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/10" />
			<DialogPrimitive.Content
				className="fixed top-1/2 left-1/2 z-50 grid w-full max-w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 gap-4 rounded-xl bg-popover p-4 text-sm text-popover-foreground ring-1 ring-foreground/10 outline-none sm:max-w-sm"
				{...props}
			>
				{children}
			</DialogPrimitive.Content>
		</DialogPrimitive.Portal>
	);
}

export function DialogTitle(
	props: React.ComponentProps<typeof DialogPrimitive.Title>,
) {
	return <DialogPrimitive.Title className="text-base font-medium" {...props} />;
}

export function DialogDescription(
	props: React.ComponentProps<typeof DialogPrimitive.Description>,
) {
	return (
		<DialogPrimitive.Description
			className="text-sm text-muted-foreground"
			{...props}
		/>
	);
}

export function DialogFooter({ children }: { children: React.ReactNode }) {
	return <div className="flex justify-end gap-2">{children}</div>;
}
