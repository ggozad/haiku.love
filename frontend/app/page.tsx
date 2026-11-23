import { ChatPage } from "@/components/chat/ChatPage";

export default function Home() {
	return (
		<div className="h-dvh">
			<ChatPage base="/api/backend" />
		</div>
	);
}
