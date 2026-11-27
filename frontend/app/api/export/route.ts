import { join } from "node:path";
import { exported } from "@/lib/export";

export const dynamic = "force-dynamic";

/** The posted app as a static site: app.zip, or why it cannot be exported. */
export async function POST(request: Request) {
	const app = await request.json().catch(() => null);
	const zip = exported(app, join(process.cwd(), "dist", "player"));
	if (Array.isArray(zip)) {
		return Response.json({ errors: zip }, { status: 400 });
	}
	return new Response(zip as Uint8Array<ArrayBuffer>, {
		headers: {
			"content-type": "application/zip",
			"content-disposition": 'attachment; filename="app.zip"',
		},
	});
}
