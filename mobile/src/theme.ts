import Constants from "expo-constants";

// The brand colour comes from the build (app.config.ts): Roman red for ElimuBora, or a school's own colour.
const extra = (Constants.expoConfig?.extra ?? {}) as Record<string, unknown>;
// Build settings arrive as JSON, where an unset value may come through as null or {}: take only real values.
const str = (v: unknown) => (typeof v === "string" && v ? v : null);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const brand: string = (str(extra.brand) && /^#[0-9a-f]{6}$/i.test(extra.brand as string) ? (extra.brand as string) : null) || "#a3172c";

/** Mix a colour with white (t > 0) or black (t < 0). */
function mix(hex: string, t: number): string {
  const n = parseInt(hex.slice(1), 16);
  const ch = [n >> 16, (n >> 8) & 255, n & 255].map((v) => Math.round(t > 0 ? v + (255 - v) * t : v * (1 + t)));
  return `#${ch.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

export const c = {
  brand, brandDark: mix(brand, -0.25), brandSoft: mix(brand, 0.95), brandLine: mix(brand, 0.75),
  ink: "#17191d", ink2: "#474c55", ink3: "#737985", line: "#e2e4e9", bg: "#f3f4f6", card: "#ffffff",
  good: "#047857", goodSoft: "#e7f6ef", warn: "#b45309", warnSoft: "#fdf2e2", bad: "#c81e1e", badSoft: "#fde8e8",
};
export const school = { name: str(extra.schoolName), tenantId: num(extra.tenantId) };
