"use client";
import { createClient, type AuthError, type Session, type SupabaseClient } from "@supabase/supabase-js";
import { arriving, dropAbandoned, moveTab, ownSignIn, placeFor, resetToken, SIGN_IN, signInKey } from "./tab";

let client: SupabaseClient | null = null;
let reset: string | null = null;

const open = (storageKey: string) => createClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!, {
  auth: { persistSession: true, autoRefreshToken: true, storageKey },
});

export function supabase(): SupabaseClient {
  if (!client) {
    if (typeof window === "undefined") return (client = open(SIGN_IN));
    const who = arriving(window.location.hash);
    if (who) moveTab(placeFor(who, sessionStorage, localStorage), sessionStorage);
    reset = resetToken(window.location.hash);
    dropAbandoned(localStorage);
    client = open(signInKey(sessionStorage));
  }
  return client;
}

/** The account a valid "forgot password" link opened, or null. Being signed in is not enough: that may be somebody else. */
export async function resettingFor(): Promise<{ id: string; email: string } | null> {
  const { data } = await supabase().auth.getSession();
  const s = data.session;
  return s && reset && s.access_token === reset ? { id: s.user.id, email: s.user.email ?? "" } : null;
}

/** Sets the account's password and signs out its other sessions. Typing the one it already has is fine. */
export async function choosePassword(password: string) {
  const { error } = await supabase().auth.updateUser({ password });
  if (error && error.code !== "same_password") throw error;
}

export async function signInAs<R extends { data: { session: Session | null }; error: AuthError | null }>(
  email: string, run: (auth: SupabaseClient["auth"]) => Promise<R>): Promise<{ session: Session | null; error: AuthError | null; moved: boolean }> {
  const place = placeFor({ email }, sessionStorage, localStorage);
  const stays = place === ownSignIn(sessionStorage);
  const { data, error } = await run((stays ? supabase() : open(place ? `${SIGN_IN}:${place}` : SIGN_IN)).auth);
  if (!stays && data.session) moveTab(place, sessionStorage);
  return { session: data.session, error, moved: !stays && !!data.session };
}
