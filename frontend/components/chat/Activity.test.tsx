// @vitest-environment jsdom

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import { Activity } from "./Activity";

afterEach(cleanup);

test("shows the reasoning and a build still running while live", () => {
	render(
		<Activity
			live
			results={new Map()}
			steps={[
				{ kind: "reasoning", id: "r1", content: "Thinking about it." },
				{
					kind: "call",
					call: {
						id: "c1",
						type: "function",
						function: {
							name: "build_app",
							arguments: '{"description": "A counter."}',
						},
					},
				},
			]}
		/>,
	);

	expect(screen.getByText("Thinking about it.")).toBeTruthy();
	expect(screen.getByText("A counter.")).toBeTruthy();
	expect(screen.getByText("Building…")).toBeTruthy();
});
