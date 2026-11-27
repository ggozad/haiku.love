import { createRoot } from "react-dom/client";
import { browserStore, Player } from "@/components/Player";
import { useMonty } from "@/lib/monty";
import "@/app/globals.css";

// An app.json that cannot be read shows as an app that is not valid.
const app: unknown = await fetch("app.json")
	.then((response) => response.json())
	.catch(() => null);
const store = browserStore(() => window.localStorage);

function Main() {
	const pool = useMonty();
	return pool ? (
		<Player
			pool={pool}
			app={app}
			store={store}
			at={`haiku.love:${location.pathname}`}
		/>
	) : null;
}

createRoot(document.getElementById("root") as HTMLElement).render(<Main />);
