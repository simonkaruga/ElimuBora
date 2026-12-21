export const kes = (cents: number | null | undefined, opts: { sign?: boolean } = {}) => {
  if (cents === null || cents === undefined) return "—";
  const v = cents / 100;
  const s = v.toLocaleString("en-KE", { minimumFractionDigits: 0, maximumFractionDigits: Number.isInteger(v) ? 0 : 2 });
  return `${opts.sign && v > 0 ? "+" : ""}KES ${s}`;
};

export const toCents = (v: string | number) => Math.round(parseFloat(String(v).replace(/,/g, "")) * 100) || 0;

export const date = (d: string | null | undefined) =>
  d ? new Date(d).toLocaleDateString("en-KE", { day: "numeric", month: "short", year: "numeric" }) : "—";

export const dateTime = (d: string | null | undefined) =>
  d ? new Date(d).toLocaleString("en-KE", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";

/** Local calendar date (YYYY-MM-DD). toISOString() would give the UTC date, which is wrong in Kenya before 03:00. */
export const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

export const label = (s: string | null | undefined) => (s || "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

export const fileSize = (n: number) =>
  n >= 1024 ** 3 ? `${(n / 1024 ** 3).toFixed(1)} GB` : n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${n ? Math.max(1, Math.round(n / 1024)) : 0} KB`;
