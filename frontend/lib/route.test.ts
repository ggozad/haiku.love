import { expect, test } from "vitest";
import * as route from "@/app/api/backend/[...path]/route";

test("the backend route forwards every method the frontend sends", () => {
	for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE"]) {
		expect(route).toHaveProperty(method);
	}
});
