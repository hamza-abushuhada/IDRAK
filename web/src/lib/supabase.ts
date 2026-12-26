"use client";
import { createClient, type AuthError, type Session, type SupabaseClient } from "@supabase/supabase-js";
import { arriving, dropAbandoned, moveTab, ownSignIn, placeFor, SIGN_IN, signInKey } from "./tab";

let client: SupabaseClient | null = null;

const open = (storageKey: string) => createClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!, {
  auth: { persistSession: true, autoRefreshToken: true, storageKey },
});

export function supabase(): SupabaseClient {
  if (!client) {
    if (typeof window === "undefined") return (client = open(SIGN_IN));
    const who = arriving(window.location.hash);
    if (who) moveTab(placeFor(who, sessionStorage, localStorage), sessionStorage);
    dropAbandoned(localStorage);
    client = open(signInKey(sessionStorage));
  }
  return client;
}

export async function signInAs<R extends { data: { session: Session | null }; error: AuthError | null }>(
  email: string, run: (auth: SupabaseClient["auth"]) => Promise<R>): Promise<{ session: Session | null; error: AuthError | null; moved: boolean }> {
  const place = placeFor({ email }, sessionStorage, localStorage);
  const stays = place === ownSignIn(sessionStorage);
  const { data, error } = await run((stays ? supabase() : open(place ? `${SIGN_IN}:${place}` : SIGN_IN)).auth);
  if (!stays && data.session) moveTab(place, sessionStorage);
  return { session: data.session, error, moved: !stays && !!data.session };
}
