import { useEffect, useState } from "react";
import { api, Json } from "./api";

export type Term = { id: number; name: string; label: string; year: number; is_current: boolean; start_date: string; end_date: string };
export type Stream = { id: number; name: string; learners: number; class_teacher_id: number | null };
export type Grade = { id: number; name: string; level: string; learners: number; streams: Stream[] };
export type VoteHead = { id: number; code: string; name: string; priority: number; is_optional: boolean };
export type Subject = { id: number; code: string; name: string; levels: string[] };

type Lookups = { terms: Term[]; grades: Grade[]; voteHeads: VoteHead[]; subjects: Subject[]; currentTerm: Term | undefined };
let cache: Lookups | null = null;
const listeners = new Set<(l: Lookups) => void>();

export async function loadLookups(force = false): Promise<Lookups> {
  if (cache && !force) return cache;
  const [terms, grades, voteHeads, subjects] = await Promise.all([
    api<Term[]>("/setup/terms"), api<Grade[]>("/setup/grades"), api<VoteHead[]>("/setup/vote-heads"), api<Subject[]>("/setup/subjects"),
  ]);
  cache = { terms, grades, voteHeads, subjects, currentTerm: terms.find((t) => t.is_current) };
  listeners.forEach((l) => l(cache!));
  return cache;
}

export const invalidateLookups = () => loadLookups(true).catch(() => undefined);

export function useLookups(): Lookups | null {
  const [l, setL] = useState<Lookups | null>(cache);
  useEffect(() => {
    listeners.add(setL);
    loadLookups().then(setL).catch(() => undefined);
    return () => {
      listeners.delete(setL);
    };
  }, []);
  return l;
}

export const allStreams = (grades: Grade[]) => grades.flatMap((g) => g.streams.map((s) => ({ ...s, label: `${g.name} ${s.name}`, grade_id: g.id })));

export type { Json };
