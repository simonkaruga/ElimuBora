import { api, session } from "../api";
import { useAction } from "./ui";

/** Ends this person's sessions everywhere except on this device. */
export function SignOutOthers({ className = "btn" }: { className?: string }) {
  const { busy, run } = useAction();
  return (
    <button className={className} disabled={busy} onClick={() =>
      confirm("Sign out of ElimuBora on every other phone and computer?") && run(async () => {
        session.set((await api("/auth/sign-out-everywhere", { method: "POST" })).token);
      }, "Signed out everywhere else")}>
      Sign out other devices
    </button>
  );
}
