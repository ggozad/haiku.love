// @vitest-environment jsdom

import type { Message } from "@ag-ui/client";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { MessageList } from "./MessageList";

const ASKED: Message = { id: "u1", role: "user", content: "A counter." };
const ANSWERED: Message = {
	id: "a1",
	role: "assistant",
	content: "Here is your counter.",
};

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
});

/** Lays out the log as scrolled to `top` of a 1000 px conversation in a 200 px view. */
function scrollTo(top: number) {
	const log = screen.getByRole("log");
	Object.defineProperties(log, {
		scrollHeight: { value: 1000, configurable: true },
		clientHeight: { value: 200, configurable: true },
		scrollTop: { value: top, configurable: true },
	});
	fireEvent.scroll(log);
}

describe("MessageList", () => {
	test("follows a growing reply while the reader is at the bottom", () => {
		const follow = vi.spyOn(Element.prototype, "scrollIntoView");
		const { rerender } = render(
			<MessageList messages={[ASKED]} running={true} />,
		);
		scrollTo(800);
		follow.mockClear();

		rerender(<MessageList messages={[ASKED, ANSWERED]} running={true} />);

		expect(follow).toHaveBeenCalled();
		expect(screen.queryByRole("button", { name: "Jump to latest" })).toBeNull();
	});

	test("stays put while the reader is reading earlier messages", () => {
		const follow = vi.spyOn(Element.prototype, "scrollIntoView");
		const { rerender } = render(
			<MessageList messages={[ASKED]} running={true} />,
		);
		scrollTo(0);
		follow.mockClear();

		rerender(<MessageList messages={[ASKED, ANSWERED]} running={true} />);

		expect(follow).not.toHaveBeenCalled();
		expect(screen.getByRole("button", { name: "Jump to latest" })).toBeTruthy();
	});

	test("jumps to the latest message on request", () => {
		const follow = vi.spyOn(Element.prototype, "scrollIntoView");
		render(<MessageList messages={[ASKED, ANSWERED]} running={false} />);
		scrollTo(0);
		follow.mockClear();

		fireEvent.click(screen.getByRole("button", { name: "Jump to latest" }));

		expect(follow).toHaveBeenCalled();
		expect(screen.queryByRole("button", { name: "Jump to latest" })).toBeNull();
	});

	test("brings the reader back when they send a message", () => {
		const follow = vi.spyOn(Element.prototype, "scrollIntoView");
		const { rerender } = render(
			<MessageList messages={[ASKED, ANSWERED]} running={false} />,
		);
		scrollTo(0);
		follow.mockClear();
		const again: Message = { id: "u2", role: "user", content: "Make it blue." };

		rerender(
			<MessageList messages={[ASKED, ANSWERED, again]} running={true} />,
		);

		expect(follow).toHaveBeenCalled();
		expect(screen.queryByRole("button", { name: "Jump to latest" })).toBeNull();
	});
});
