/** "Install ElimuBora on this computer": Chrome and Edge offer it on Windows, Mac, Linux, Android and Chromebooks.
 * The installed app opens in its own window and starts with no internet. */
import { useEffect, useState } from "react";

type Prompt = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> };
let waiting: Prompt | null = null;
const listeners = new Set<() => void>();

window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault(); // offered from our own button instead of the browser's bar
  waiting = e as Prompt;
  listeners.forEach((f) => f());
});
window.addEventListener("appinstalled", () => { waiting = null; listeners.forEach((f) => f()); });

export function useInstall(): (() => Promise<void>) | null {
  const [, bump] = useState(0);
  useEffect(() => {
    const f = () => bump((n) => n + 1);
    listeners.add(f);
    return () => { listeners.delete(f); };
  }, []);
  if (!waiting) return null;
  return async () => {
    const p = waiting;
    waiting = null;
    listeners.forEach((f) => f());
    await p?.prompt();
  };
}
