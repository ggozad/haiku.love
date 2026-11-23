import Link from "next/link";
import { Chat } from "@/components/Chat";

export default function Home() {
	return (
		<div className="space-y-4">
			<header className="flex items-baseline gap-4">
				<h1 className="text-xl">haiku.love</h1>
				<Link className="text-sm underline" href="/preview">
					Preview an app
				</Link>
			</header>
			<Chat url="/api/agent" />
		</div>
	);
}
