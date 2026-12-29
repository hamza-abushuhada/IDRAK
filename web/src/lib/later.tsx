"use client";
import { useEffect, useState, type ComponentType } from "react";

type Load<P> = () => Promise<{ default: ComponentType<P> }>;

/**
 * A component whose code downloads beside the page instead of before it. `Waiting` keeps its place until then, and
 * `Failed` takes over if it never arrives (after a second try). A page that always shows it calls `warm` when it loads;
 * one that may need it soon calls `warmAfter`, which leaves the line free until the page itself is here.
 *
 * Not React.lazy: React holds back a Suspense reveal for up to 300 ms, and code that is already here should show at once.
 */
export function later<P extends object>(fetch: Load<P>, Waiting: ComponentType<P>, Failed: ComponentType<P> = Waiting) {
  let ready: ComponentType<P> | null = null;
  const load = () => fetch().catch(fetch).then((m) => (ready = m.default), () => Failed);

  function Later(props: P) {
    const [Loaded, setLoaded] = useState<ComponentType<P> | null>(() => ready);
    useEffect(() => {
      if (Loaded) return;
      let here = true;
      void load().then((c) => { if (here) setLoaded(() => c); });
      return () => { here = false; };
    }, [Loaded]);
    return Loaded ? <Loaded {...props} /> : <Waiting {...props} />;
  }
  const warm = () => { if (typeof window !== "undefined" && !ready) void load(); };
  const warmAfter = () => {
    if (typeof window === "undefined") return;
    if (document.readyState === "complete") warm();
    else window.addEventListener("load", warm, { once: true });
  };
  return { Later, warm, warmAfter };
}
