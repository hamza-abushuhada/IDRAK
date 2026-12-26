"use client";
import { useState } from "react";
import clsx from "clsx";
import { useSession } from "./session";

function useMyPhoto(): string | null {
  const { me, session } = useSession();
  const google = session?.user.user_metadata as { avatar_url?: string; picture?: string } | undefined;
  return me?.avatar_url || google?.avatar_url || google?.picture || null;
}

export default function Avatar({ size = 36, className }: { size?: number; className?: string }) {
  const { me } = useSession();
  const photo = useMyPhoto();
  const [broken, setBroken] = useState<string | null>(null);
  const letter = (me?.full_name || me?.email || "?").trim().slice(0, 1).toUpperCase();
  return (
    <span className={clsx("relative grid shrink-0 place-items-center overflow-hidden rounded-full bg-terra-soft font-serif text-terra-2", className)}
      style={{ width: size, height: size, fontSize: size * 0.42 }}>
      {letter}
      {photo && broken !== photo && (
        <img src={photo} alt="" referrerPolicy="no-referrer" onError={() => setBroken(photo)} className="absolute inset-0 size-full object-cover" />
      )}
    </span>
  );
}
