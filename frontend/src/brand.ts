/** The school's own colour across the portal. The stylesheet's --brand-* shades (Roman red by default) are worked
 * out from the one colour the school picked, darkened if needed so white text on buttons stays readable. */

type RGB = [number, number, number];

const SHADES = ["950", "900", "800", "700", "600", "200", "100", "50"] as const;

function rgb(hex: string): RGB | null {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

const hex = (c: RGB) => `#${c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;
const mix = (a: RGB, b: RGB, t: number): RGB => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

function luminance(c: RGB): number {
  const [r, g, b] = c.map((v) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Contrast of white text on this colour (WCAG). */
export const whiteContrast = (c: RGB) => 1.05 / (luminance(c) + 0.05);

/** The shades for a colour, or null for a colour that is not #rrggbb. */
export function shades(colour: string): Record<string, string> | null {
  let base = rgb(colour);
  if (!base) return null;
  const black: RGB = [0, 0, 0], white: RGB = [255, 255, 255];
  for (let i = 0; i < 20 && whiteContrast(base) < 4.5; i++) base = mix(base, black, 0.08); // a light colour: darken it
  const out: Record<string, string> = {
    "950": hex(mix(base, black, 0.78)), "900": hex(mix(base, black, 0.62)), "800": hex(mix(base, black, 0.25)),
    "700": hex(base), "600": hex(mix(base, white, 0.14)), "200": hex(mix(base, white, 0.75)),
    "100": hex(mix(base, white, 0.88)), "50": hex(mix(base, white, 0.95)),
  };
  return out;
}

/** Use the school's colour, or go back to ElimuBora's own with null. */
export function applyBrand(colour: string | null | undefined, el: HTMLElement = document.documentElement) {
  const s = colour ? shades(colour) : null;
  for (const k of SHADES) {
    if (s) el.style.setProperty(`--brand-${k}`, s[k]);
    else el.style.removeProperty(`--brand-${k}`);
  }
}
