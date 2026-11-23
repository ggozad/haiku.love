import type * as React from "react";

function Alert({ children }: { children: React.ReactNode }) {
	return (
		<div
			role="alert"
			className="w-full rounded-lg border bg-card px-2.5 py-2 text-sm text-muted-foreground"
		>
			{children}
		</div>
	);
}

export { Alert };
