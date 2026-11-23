// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { activeSession, rememberSession } from "./backend";
import {
	loadDraft,
	loadPending,
	saveDraft,
	savePending,
	settlePending,
} from "./chat";

beforeEach(() => {
	sessionStorage.clear();
	localStorage.clear();
});

afterEach(() => vi.restoreAllMocks());

describe("with storage", () => {
	test("keeps the draft until it is emptied", () => {
		saveDraft("s1", "A counter.");
		expect(loadDraft("s1")).toBe("A counter.");

		saveDraft("s1", "");
		expect(loadDraft("s1")).toBe("");
	});

	test("forgets a pending run only when it is still the pending one", () => {
		savePending("s1", { runId: "r2", text: "A counter." });

		settlePending("s1", "r1");
		expect(loadPending("s1")).toEqual({ runId: "r2", text: "A counter." });
		settlePending("s1", "r2");
		expect(loadPending("s1")).toBeNull();
	});

	test("remembers the session open last", () => {
		rememberSession("s1");

		expect(activeSession()).toBe("s1");
	});
});

describe("where the browser refuses storage", () => {
	beforeEach(() => {
		for (const method of ["getItem", "setItem", "removeItem"] as const)
			vi.spyOn(Storage.prototype, method).mockImplementation(() => {
				throw new DOMException("refused", "SecurityError");
			});
	});

	test("keeps no draft, pending run or session", () => {
		saveDraft("s1", "A counter.");
		savePending("s1", { runId: "r1", text: "A counter." });
		settlePending("s1", "r1");
		rememberSession("s1");

		expect(loadDraft("s1")).toBe("");
		expect(loadPending("s1")).toBeNull();
		expect(activeSession()).toBeNull();
	});
});
