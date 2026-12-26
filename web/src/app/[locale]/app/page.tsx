"use client";
import ChatHistory from "@/components/assistant/ChatHistory";
import ChatScreen from "@/components/assistant/ChatScreen";

export default function AiPage() {
  return (
    <div className="flex h-dvh flex-col">
      <div className="no-print flex h-[68px] shrink-0 items-center justify-end gap-1.5 px-3 sm:gap-2 sm:px-6 lg:h-[80px]"><ChatHistory /></div>
      <div className="flex min-h-0 flex-1 flex-col"><ChatScreen /></div>
    </div>
  );
}
