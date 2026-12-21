/** Charts drawn as plain SVG: no chart library. One series each, in the school's red, so colour never has to tell
 * two things apart; labels and the table view do. Thin marks, rounded data ends on the baseline, a recessive grid,
 * and a tooltip on hover or tap. */
import { ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Card } from "./ui";

export type Point = { key: string; label: string; value: number | null; tip?: string };

function useWidth<T extends HTMLElement>(): [React.RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setW(Math.floor(e.contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** Round numbers for the axis: 0, then up to 3 steps that read well. */
function ticks(max: number, count = 3): number[] {
  if (max <= 0) return [0];
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  return Array.from({ length: Math.ceil(max / step) + 1 }, (_, i) => i * step);
}

function Tip({ x, y, w, children }: { x: number; y: number; w: number; children: ReactNode }) {
  const left = Math.min(Math.max(x, 70), w - 70);
  return <div className="viz-tip" style={{ left, top: y }} role="status">{children}</div>;
}

const PAD = { top: 14, right: 8, bottom: 26, left: 52 };

/** Columns over time, e.g. money collected each day. */
export function Columns({ data, height = 220, fmt, axisFmt }: { data: Point[]; height?: number; fmt: (v: number) => string; axisFmt: (v: number) => string }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(0, ...data.map((d) => d.value || 0));
  const ys = ticks(max || 1);
  const top = ys[ys.length - 1] || 1;
  const iw = Math.max(0, w - PAD.left - PAD.right), ih = height - PAD.top - PAD.bottom;
  const slot = data.length ? iw / data.length : 0;
  const bw = Math.max(2, Math.min(28, slot - 2)); // a 2px gap between neighbours
  const y = (v: number) => PAD.top + ih - (v / top) * ih;
  const every = Math.max(1, Math.ceil(data.length / Math.max(1, Math.floor(iw / 56))));
  const h = hover !== null ? data[hover] : null;
  return (
    <div ref={ref} className="viz" onMouseLeave={() => setHover(null)}>
      {w > 0 && <svg width={w} height={height} role="img" aria-label="Column chart; use Table for the figures">
        {ys.map((t) => <g key={t}><line x1={PAD.left} x2={w - PAD.right} y1={y(t)} y2={y(t)} className={t ? "viz-grid" : "viz-base"} />
          <text x={PAD.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="viz-axis">{axisFmt(t)}</text></g>)}
        {data.map((d, i) => {
          const v = d.value || 0, x = PAD.left + i * slot + (slot - bw) / 2, bh = (v / top) * ih;
          const r = Math.min(4, bw / 2, bh);
          return <g key={d.key}>
            {v > 0 && <path d={`M${x},${y(0)} v${-(bh - r)} q0,${-r} ${r},${-r} h${bw - 2 * r} q${r},0 ${r},${r} v${bh - r} z`} className={`viz-mark ${hover !== null && hover !== i ? "dim" : ""}`} />}
            {i % every === 0 && <text x={x + bw / 2} y={height - 8} textAnchor="middle" className="viz-axis">{d.label}</text>}
            <rect x={PAD.left + i * slot} y={PAD.top} width={slot} height={ih} fill="transparent" onMouseEnter={() => setHover(i)} onClick={() => setHover(i)} />
          </g>;
        })}
      </svg>}
      {h && hover !== null && <Tip x={PAD.left + hover * slot + slot / 2} y={Math.max(4, y(h.value || 0) - 46)} w={w}><strong>{fmt(h.value || 0)}</strong><span>{h.tip || h.label}</span></Tip>}
    </div>
  );
}

/** A line over time with a crosshair, e.g. the share of learners present each day. Gaps stay gaps. */
export function Line({ data, height = 220, fmt, min, max }: { data: Point[]; height?: number; fmt: (v: number) => string; min?: number; max?: number }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const vals = data.map((d) => d.value).filter((v): v is number => v !== null);
  const lo = min ?? Math.max(0, Math.floor((Math.min(...vals, 100) - 5) / 10) * 10);
  const hi = max ?? Math.ceil(Math.max(...vals, lo + 10) / 10) * 10;
  const iw = Math.max(0, w - PAD.left - PAD.right), ih = height - PAD.top - PAD.bottom;
  const x = (i: number) => PAD.left + (data.length > 1 ? (i / (data.length - 1)) * iw : iw / 2);
  const y = (v: number) => PAD.top + ih - ((v - lo) / (hi - lo || 1)) * ih;
  const steps = [lo, (lo + hi) / 2, hi];
  let path = "", pen = false;
  data.forEach((d, i) => { if (d.value === null) { pen = false; return; } path += `${pen ? "L" : "M"}${x(i)},${y(d.value)} `; pen = true; });
  const area = vals.length > 1 ? `${path} L${x(data.length - 1)},${y(lo)} L${x(0)},${y(lo)} Z` : "";
  const every = Math.max(1, Math.ceil(data.length / Math.max(1, Math.floor(iw / 56))));
  const pick = (e: React.MouseEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    setHover(Math.round(((e.clientX - box.left) / box.width) * (data.length - 1)));
  };
  const h = hover !== null ? data[hover] : null;
  return (
    <div ref={ref} className="viz" onMouseLeave={() => setHover(null)}>
      {w > 0 && <svg width={w} height={height} role="img" aria-label="Line chart; use Table for the figures">
        <defs><linearGradient id="viz-fade" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="var(--chart)" stopOpacity=".16" /><stop offset="1" stopColor="var(--chart)" stopOpacity="0" /></linearGradient></defs>
        {steps.map((t) => <g key={t}><line x1={PAD.left} x2={w - PAD.right} y1={y(t)} y2={y(t)} className={t === lo ? "viz-base" : "viz-grid"} />
          <text x={PAD.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="viz-axis">{fmt(t)}</text></g>)}
        {area && <path d={area.replace(/M/g, (m, i) => (i ? "L" : m))} fill="url(#viz-fade)" />}
        <path d={path} className="viz-line" />
        {data.map((d, i) => i % every === 0 && <text key={d.key} x={x(i)} y={height - 8} textAnchor="middle" className="viz-axis">{d.label}</text>)}
        {h && hover !== null && <line x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={PAD.top + ih} className="viz-cross" />}
        {h && hover !== null && h.value !== null && <circle cx={x(hover)} cy={y(h.value)} r={5} className="viz-dot" />}
        <rect x={PAD.left} y={PAD.top} width={iw} height={ih} fill="transparent" onMouseMove={pick} onClick={pick} />
      </svg>}
      {h && hover !== null && <Tip x={x(hover)} y={Math.max(4, (h.value !== null ? y(h.value) : PAD.top) - 50)} w={w}><strong>{h.value === null ? "Not marked" : fmt(h.value)}</strong><span>{h.tip || h.label}</span></Tip>}
    </div>
  );
}

/** Labelled horizontal bars, largest first: names and values are always visible, so no legend is needed. */
export function Bars({ data, fmt, note }: { data: Point[]; fmt: (v: number) => string; note?: (d: Point) => ReactNode }) {
  const max = Math.max(1, ...data.map((d) => d.value || 0));
  return (
    <div className="hbars">
      {data.map((d) => (
        <div key={d.key} className="hbar" title={d.tip}>
          <div className="hbar-label">{d.label}{note && <span className="muted small"> {note(d)}</span>}</div>
          <div className="hbar-track"><i style={{ width: `${((d.value || 0) / max) * 100}%` }} /></div>
          <div className="hbar-value num">{fmt(d.value || 0)}</div>
        </div>
      ))}
    </div>
  );
}

/** A small trend inside a figure tile. Decorative: the figure beside it says the same in words. */
export function Spark({ values, height = 34 }: { values: number[]; height?: number }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const max = Math.max(...values), min = Math.min(...values);
  const x = (i: number) => (values.length > 1 ? (i / (values.length - 1)) * (w - 4) + 2 : w / 2);
  const y = (v: number) => height - 3 - (max > min ? (v - min) / (max - min) : 0.5) * (height - 6); // the shape, not the size
  const line = values.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join(" ");
  return (
    <div ref={ref} className="spark" aria-hidden="true">
      {w > 0 && values.length > 1 && <svg width={w} height={height}>
        <path d={`${line} L${x(values.length - 1)},${height} L${x(0)},${height} Z`} fill="var(--brand-100)" opacity=".7" />
        <path d={line} className="viz-line thin" />
        <circle cx={x(values.length - 1)} cy={y(values[values.length - 1])} r={3} className="viz-dot" />
      </svg>}
    </div>
  );
}

/** A card holding one chart, with the same figures as a table one tap away. */
export function ChartCard({ title, sub, rows, cols, children, actions }: { title: string; sub?: ReactNode; rows: ReactNode[][]; cols: string[]; children: ReactNode; actions?: ReactNode }) {
  const [table, setTable] = useState(false);
  useEffect(() => setTable(false), [title]);
  return (
    <Card title={<>{title}{sub && <div className="muted small" style={{ fontWeight: 400, marginTop: 2 }}>{sub}</div>}</>}
      actions={<>{actions}<div className="seg sm" role="group" aria-label="Show as"><button className={table ? "" : "on"} onClick={() => setTable(false)}>Chart</button><button className={table ? "on" : ""} onClick={() => setTable(true)}>Table</button></div></>}>
      {table ? (
        <div className="table-wrap viz-table"><table><thead><tr>{cols.map((c, i) => <th key={c} className={i ? "num" : ""}>{c}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={j ? "num" : ""}>{c}</td>)}</tr>)}</tbody></table></div>
      ) : children}
    </Card>
  );
}
