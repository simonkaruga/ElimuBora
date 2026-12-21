import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { api, Json, session } from "./api";

/** The school's standing with ElimuBora. Parents and learners only get the feature list. */
export type Billing = {
  features: string[]; status?: string; read_only?: boolean; plan?: string; effective_plan?: string; pending_plan?: string | null;
  trial_days_left?: number | null; message?: string | null;
  /** long unpaid: only the director can sign in, to pay or download the school's records */
  staff_blocked?: boolean; locked_days?: number; blocks_on?: string | null;
};

export type Me = {
  user: { id: number; full_name: string; phone: string; email: string | null };
  active: { membership_id: number; tenant_id: number; school: string; role: string; duties?: string[] };
  memberships: { membership_id: number; tenant_id: number; school: string; role: string }[];
  school: { id: number; name: string; kind: string; paybill: string | null; slug?: string; brand_colour?: string | null; logo?: string | null; cover?: string | null };
  billing?: Billing;
  security?: { mfa_enabled: boolean; signed_in_with: string | null; mfa_required: boolean };
  support?: { id: number; reason: string; ends_at: string };
};

type Ctx = { me: Me | null; loading: boolean; refresh: () => Promise<void>; signIn: (res: Json) => Promise<boolean>; signOut: () => void };
const AuthCtx = createContext<Ctx>(null as unknown as Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const refresh = useCallback(async () => {
    if (!session.token) {
      setMe(null);
      setLoading(false);
      return;
    }
    try {
      const m = await api<Me>("/auth/me");
      setMe(m);
      if (!session.support) localStorage.setItem("eb_me", JSON.stringify(m));
    } catch (e) {
      const cached = localStorage.getItem("eb_me"); // offline: keep the last known session
      if (cached && !navigator.onLine) setMe(JSON.parse(cached));
      else setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    refresh();
  }, [refresh]);
  /** Returns false when the user must still choose a school. */
  const signIn = useCallback(async (res: Json) => {
    if (res.token) {
      session.set(res.token);
      await refresh();
      return true;
    }
    return false;
  }, [refresh]);
  const signOut = useCallback(() => {
    if (session.support) { // leaving a support view: back to the partner portal
      session.clear();
      location.href = "/platform";
      return;
    }
    session.clear();
    localStorage.removeItem("eb_me");
    setMe(null);
    location.href = "/login";
  }, []);
  return <AuthCtx.Provider value={{ me, loading, refresh, signIn, signOut }}>{children}</AuthCtx.Provider>;
}

export const useAuth = () => useContext(AuthCtx);

/** Is a feature in the school's plan? (An older cached session has no list: assume yes, the API decides.) */
export const has = (me: Me | null, feature?: string) => !feature || !me?.billing || me.billing.features.includes(feature);
export const can = (me: Me | null, ...roles: string[]) => !!me && roles.includes(me.active.role);
/** A general staff login the head gave this duty: "nurse" (sick bay, health notes) or "office" (learner register). */
export const duty = (me: Me | null, d: string) => !!me && me.active.role === "staff" && !!me.active.duties?.includes(d);
export const FINANCE = ["director", "principal", "bursar"];
export const ADMIN = ["director", "principal"];
export const ACADEMIC = ["director", "principal", "deputy", "teacher"];
