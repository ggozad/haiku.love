import type { NextConfig } from "next";

const nextConfig: NextConfig = {
	agentRules: false,
	// Read when `next build` runs: the destination is fixed in the build.
	async rewrites() {
		return [
			{
				source: "/api/agent",
				destination:
					process.env.HAIKU_LOVE_AGENT_URL ?? "http://127.0.0.1:8000/agent",
			},
		];
	},
};

export default nextConfig;
