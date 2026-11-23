// Headers that describe one hop, or that the upstream fetch sets itself.
const REQUEST_HEADERS_DROPPED = [
	"connection",
	"content-length",
	"host",
	"keep-alive",
	"transfer-encoding",
];
// fetch has already decoded the upstream body.
const RESPONSE_HEADERS_DROPPED = [
	"connection",
	"content-encoding",
	"content-length",
	"keep-alive",
	"transfer-encoding",
];

/**
 * Forwards a request to `base` + `path`, streaming both bodies. The browser's
 * abort signal goes along, so a browser that stops reading closes the
 * upstream request too.
 */
export async function proxy(
	request: Request,
	base: string,
	path: string[],
): Promise<Response> {
	const target = `${base.replace(/\/+$/, "")}/${path
		.map(encodeURIComponent)
		.join("/")}${new URL(request.url).search}`;
	const headers = new Headers(request.headers);
	for (const name of REQUEST_HEADERS_DROPPED) headers.delete(name);
	const hasBody = request.method !== "GET" && request.method !== "HEAD";

	let upstream: Response;
	try {
		upstream = await fetch(target, {
			method: request.method,
			headers,
			body: hasBody ? request.body : undefined,
			// Node's fetch sends a streamed request body only in half-duplex mode.
			duplex: "half",
			signal: request.signal,
			redirect: "manual",
		} as RequestInit);
	} catch (error) {
		if (request.signal.aborted) return new Response(null, { status: 499 });
		return Response.json(
			{ error: `${base} is unreachable: ${(error as Error).message}` },
			{ status: 502 },
		);
	}

	const responseHeaders = new Headers(upstream.headers);
	for (const name of RESPONSE_HEADERS_DROPPED) responseHeaders.delete(name);
	return new Response(upstream.body, {
		status: upstream.status,
		statusText: upstream.statusText,
		headers: responseHeaders,
	});
}

/** The backend the frontend forwards `/api/backend` to, read when a request arrives. */
export function backendUrl(): string {
	return process.env.HAIKU_LOVE_BACKEND_URL || "http://127.0.0.1:8000";
}
