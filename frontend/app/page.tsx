import Link from "next/link";

export default function Home() {
	return (
		<main className="space-y-2">
			<h1 className="text-xl">haiku.love</h1>
			<Link className="underline" href="/preview">
				Preview an app
			</Link>
		</main>
	);
}
