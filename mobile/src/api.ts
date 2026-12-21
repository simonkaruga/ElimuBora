import * as SecureStore from "expo-secure-store";
import Constants from "expo-constants";
import { Platform } from "react-native";

// Set the live server in app.json under expo.extra.apiUrl before a store build. Left empty, the app talks to
// a dev API on this computer (10.0.2.2 is the computer as seen from the Android emulator).
const configured = Constants.expoConfig?.extra?.apiUrl;
export const API_URL: string = (typeof configured === "string" ? configured.replace(/\/$/, "") : "") || (Platform.OS === "android" ? "http://10.0.2.2:8100" : "http://localhost:8100");
const KEY = "eb_token";

export type Json = Record<string, any>;
let token: string | null = null;
let onSignedOut: () => void = () => undefined;

// Phones keep the sign-in in the Keychain / Keystore. The web preview (for testing only) uses sessionStorage.
const web = Platform.OS === "web";
export async function loadToken() {
  try { token = web ? sessionStorage.getItem(KEY) : await SecureStore.getItemAsync(KEY); } catch { token = null; }
  return token;
}
export async function saveToken(t: string | null) {
  token = t;
  try {
    if (web) { if (t) sessionStorage.setItem(KEY, t); else sessionStorage.removeItem(KEY); }
    else if (t) await SecureStore.setItemAsync(KEY, t); else await SecureStore.deleteItemAsync(KEY);
  } catch { /* the session still works until the app closes */ }
}
export function whenSignedOut(fn: () => void) { onSignedOut = fn; }

export class ApiError extends Error { constructor(message: string, public status: number) { super(message); } }

export async function api<T = any>(path: string, opts: { body?: Json; method?: string; token?: string } = {}): Promise<T> {
  const auth = opts.token ?? token;
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api${path}`, {
      method: opts.method ?? (opts.body ? "POST" : "GET"),
      headers: { "Content-Type": "application/json", ...(auth ? { Authorization: `Bearer ${auth}` } : {}) },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError("No connection. Check your internet and try again.", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !opts.token && token) { await saveToken(null); onSignedOut(); }
  if (!res.ok) {
    const d = (data as Json).detail;
    throw new ApiError(typeof d === "string" ? d : "Something went wrong. Try again.", res.status);
  }
  return data as T;
}

export const kes = (cents: number) => `KES ${(cents / 100).toLocaleString("en-KE", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
// 254712345678 -> 0712 345 678, the way Kenyans write a number.
export const phone = (p: string) => {
  const d = String(p).replace(/\D/g, "");
  const local = d.startsWith("254") && d.length === 12 ? "0" + d.slice(3) : d;
  return local.length === 10 ? `${local.slice(0, 4)} ${local.slice(4, 7)} ${local.slice(7)}` : String(p);
};
export const date = (s: string) => new Date(s).toLocaleDateString("en-KE", { day: "numeric", month: "short", year: "numeric" });
