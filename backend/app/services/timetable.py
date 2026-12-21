"""Timetable generator.

Hard rules, never broken: a class, a teacher and a shared room are in one lesson at a time (compared by clock time,
so a teacher can move between primary and junior classes that keep different bells); classes taught together (a joint
lesson or an option block) are free at the same moment, with every teacher and room of the block; a teacher is not used when
unavailable or above their daily limit; a double lesson is two periods back to back with no break between.
Preferred: each subject once a day, spread over the week, and an even day for teachers.

Method: place the hardest lessons first; when a lesson fits nowhere, put it where it disturbs least, take out the
lessons in its way and place those again. Lessons that keep getting in the way grow heavier, which stops loops.
What cannot be placed is reported, never hidden."""
import random
import time
from dataclasses import dataclass, field
from math import ceil

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def span(start: int, end: int) -> int:
    """A stretch of the day as a bitmask, one bit per minute: two lessons overlap when their masks share a bit."""
    return ((1 << (end - start)) - 1) << start


def period_mask(p: dict) -> int:
    return span(minutes(p["start"]), minutes(p["end"]))


def starts(periods: list[dict], size: int) -> list[int]:
    """Periods where a lesson of this size can begin."""
    out = []
    for i, p in enumerate(periods):
        if p.get("break"):
            continue
        if size == 1:
            out.append(i)
        elif i + 1 < len(periods) and not periods[i + 1].get("break") and periods[i + 1]["start"] == p["end"]:
            out.append(i)
    return out


@dataclass
class Unit:
    """One lesson to place: a single, or a double that stays together. Usually one class, one teacher and at most
    one room; a joint lesson has several classes, an option block several of each. Its classes keep the same bells."""
    classes: tuple[int, ...]
    load: int
    teachers: tuple[int, ...] = ()
    rooms: tuple[int, ...] = ()
    size: int = 1
    fixed: tuple[int, int] | None = None  # (day, period), for locked lessons


@dataclass
class Problem:
    bells: dict[int, dict]  # class -> {"days": 5, "periods": [...]}
    units: list[Unit]
    blocked: dict[int, dict[int, int]] = field(default_factory=dict)  # teacher -> day -> mask of unavailable time
    max_per_day: dict[int, int] = field(default_factory=dict)


def solve(p: Problem, budget: float = 20.0, seed: int | None = None) -> dict[int, tuple[int, int]]:
    """Return {unit index: (day, first period)}; units missing from it could not be placed."""
    rnd = random.Random(seed)
    masks = {c: [0 if x.get("break") else period_mask(x) for x in b["periods"]] for c, b in p.bells.items()}

    def mask_of(u: Unit, s: int) -> int:
        of = masks[u.classes[0]]
        return of[s] | (of[s + 1] if u.size == 2 else 0)

    slots: dict[int, list[tuple[int, int, int]]] = {}  # unit -> [(day, period, mask)] its teachers could take
    cache: dict[tuple, list] = {}
    for i, u in enumerate(p.units):
        key = (u.classes[0], u.teachers, u.size)
        if key not in cache:
            off: dict[int, int] = {}
            for t in u.teachers:
                for d, m in p.blocked.get(t, {}).items():
                    off[d] = off.get(d, 0) | m
            b = p.bells[u.classes[0]]
            opts = []
            for d in range(b["days"]):
                for s in starts(b["periods"], u.size):
                    m = mask_of(u, s)
                    if not m & off.get(d, 0):
                        opts.append((d, s, m))
            cache[key] = opts
        slots[i] = cache[key]

    by_load: dict[int, list[int]] = {}
    for i, u in enumerate(p.units):
        by_load.setdefault(u.load, []).append(i)
    # lessons of one subject a day: one, unless the week has more lessons than days the teacher can come
    per_day = {ld: ceil(len(us) / max(1, len({s[0] for i in us for s in slots[i]}))) for ld, us in by_load.items()}

    at: dict[int, tuple[int, int, int]] = {}  # unit -> (day, period, mask)
    cls_at: dict[tuple, int] = {}  # (class, day, period) -> unit
    teacher_at: dict[tuple, set[int]] = {}  # (teacher, day) -> units
    room_at: dict[tuple, set[int]] = {}
    load_at: dict[tuple, set[int]] = {}

    def put(i: int, d: int, s: int, m: int) -> None:
        u = p.units[i]
        at[i] = (d, s, m)
        for c in u.classes:
            for k in range(u.size):
                cls_at[(c, d, s + k)] = i
        for t in u.teachers:
            teacher_at.setdefault((t, d), set()).add(i)
        for r in u.rooms:
            room_at.setdefault((r, d), set()).add(i)
        load_at.setdefault((u.load, d), set()).add(i)

    def take(i: int) -> None:
        u = p.units[i]
        d, s, _ = at.pop(i)
        for c in u.classes:
            for k in range(u.size):
                del cls_at[(c, d, s + k)]
        for t in u.teachers:
            teacher_at[(t, d)].discard(i)
        for r in u.rooms:
            room_at[(r, d)].discard(i)
        load_at[(u.load, d)].discard(i)

    # a block is worth, and as hard to move as, the lessons of all its classes
    base = [float(len(u.classes)) for u in p.units]
    worth = [u.size * len(u.classes) for u in p.units]
    weight = list(base)

    def in_the_way(i: int, d: int, s: int, m: int, strict: bool = True) -> set[int]:
        u = p.units[i]
        out = {cls_at[k] for k in ((c, d, s + n) for c in u.classes for n in range(u.size)) if k in cls_at}
        for r in u.rooms:
            out |= {j for j in room_at.get((r, d), ()) if at[j][2] & m}
        for t in u.teachers:
            day = teacher_at.get((t, d), set())
            out |= {j for j in day if at[j][2] & m}
            cap = p.max_per_day.get(t)
            if cap:
                stay = sorted((j for j in day if j not in out), key=lambda j: (j in fixed, weight[j]))
                load = sum(p.units[j].size for j in stay) + u.size
                while load > cap and stay:
                    j = stay.pop(0)
                    out.add(j)
                    load -= p.units[j].size
                if load > cap:
                    return {-1}  # a double for a teacher limited to one lesson a day
        if strict:
            same = [j for j in load_at.get((u.load, d), ()) if j not in out]
            if len(same) >= per_day[u.load]:
                out |= set(sorted(same, key=lambda j: (j in fixed, weight[j]))[:len(same) - per_day[u.load] + 1])
        return out

    def taste(i: int, d: int, s: int) -> float:
        """Small preferences, always less than the cost of moving a lesson."""
        u = p.units[i]
        c = rnd.random() * 0.05
        for t in u.teachers:
            c += 0.02 * sum(p.units[j].size for j in teacher_at.get((t, d), ()))
        if len(by_load[u.load]) <= 3:  # few lessons a week: not on neighbouring days
            c += 0.1 * (bool(load_at.get((u.load, d - 1))) + bool(load_at.get((u.load, d + 1))))
        c += 0.02 * sum(1 for j in by_load[u.load] if j in at and at[j][1] == s)  # vary the time of day
        return c

    fixed = {i for i, u in enumerate(p.units) if u.fixed}

    def reset(places: dict[int, tuple[int, int]]) -> None:
        for i in list(at):
            take(i)
        for i, (d, s) in places.items():
            put(i, d, s, mask_of(p.units[i], s))

    locked = {i: p.units[i].fixed for i in fixed}
    load_of: dict = {}
    for u in p.units:
        for k in (*(("c", c) for c in u.classes), *(("t", t) for t in u.teachers), *(("r", r) for r in u.rooms)):
            load_of[k] = load_of.get(k, 0) + u.size

    def hardness(i: int):
        u = p.units[i]
        busiest = max(*(load_of[("c", c)] for c in u.classes), *(load_of[("t", t)] for t in u.teachers),
                      *(load_of[("r", r)] * 1.5 for r in u.rooms), 0)
        together = len(u.classes) + len(u.teachers) + len(u.rooms)
        return (len(slots[i]) - busiest * 0.5 - 4 * max(0, together - 3), -u.size)

    order = sorted((i for i in range(len(p.units)) if i not in fixed and slots[i]), key=hardness, reverse=True)
    goal = sum(worth[i] for i in order)
    best, best_size = dict(locked), 0
    patience = 6000 + 10 * len(p.units)
    t_end = time.monotonic() + budget
    # How fast a lesson that gets in the way grows heavier decides where the search gets stuck, and no one speed is
    # best for every school: when one stops improving, start again with another and keep the best week found.
    for step in (0.1, 0.03, 1.0):
        if best_size == goal or time.monotonic() > t_end:
            break
        reset(locked)
        weight[:] = base
        todo, placed, top, since = list(order), 0, -1, 0
        while todo and since < patience and time.monotonic() < t_end:
            i = todo.pop()
            choice, cost, clear = None, None, set()
            for d, s, m in slots[i]:
                block = in_the_way(i, d, s, m)
                if -1 in block or block & fixed:
                    continue
                c = sum(weight[j] for j in block) * 10 + taste(i, d, s)
                if cost is None or c < cost:
                    choice, cost, clear = (d, s, m), c, block
            since += 1
            if choice is None:
                continue  # only locked lessons stand in the way: it cannot be placed
            for j in clear:
                take(j)
                placed -= worth[j]
                weight[j] += step
                todo.append(j)
            if clear:
                rnd.shuffle(todo)
            put(i, *choice)
            placed += worth[i]
            if placed > top:
                top, since = placed, 0
                if top > best_size:
                    best, best_size = {k: v[:2] for k, v in at.items()}, top

    # last resort: a second lesson of the same subject that day is better than a missing lesson
    reset(best)
    for i in range(len(p.units)):
        if i not in at:
            free = [(taste(i, d, s), d, s, m) for d, s, m in slots[i] if not in_the_way(i, d, s, m, strict=False)]
            if free:
                put(i, *min(free)[1:])
    return {i: v[:2] for i, v in at.items()}


# ------------------------------------------------------------------ starting points offered to a school

# Lessons a week by learning area, from the ministry's CBE timetabling guidelines (2024), with the indigenous
# language (2) in Grades 1-3, so each level fills its bell exactly (lower primary: 6 a day, 30 a week). The pastoral
# programme (PPI) is one more a week at every level, held outside the daily periods ("6 lessons per day and one PPI
# per week"), so it is not counted here. Senior school depends on each learner's pathway, so is left to the school.
USUAL = {
    "pre_primary": {"LIT": 5, "NUM": 5, "CRA": 6, "ENV": 5, "CRE": 3},
    "lower": {"ENG": 5, "KIS": 4, "MAT": 5, "CRE": 3, "ENV": 4, "CRA": 7, "IND": 2},
    "upper": {"ENG": 5, "KIS": 4, "MAT": 5, "CRE": 3, "SCT": 4, "AGN": 4, "SST": 3, "CAS": 6},
    "junior": {"ENG": 5, "KIS": 4, "MAT": 5, "CRE": 4, "SST": 4, "ISC": 5, "PTS": 4, "AGN": 4, "CAS": 5},
}


def usual_for(level: str, grade_name: str) -> dict[str, int]:
    if level == "primary":
        digits = "".join(ch for ch in grade_name if ch.isdigit())
        return USUAL["lower" if digits and int(digits) <= 3 else "upper"]
    return USUAL.get(level, {})


def _day(start: str, plan: list) -> list[dict]:
    """Build periods from lesson lengths and named breaks: [40, 40, ("Break", 10), ...]."""
    t, n, out = minutes(start), 0, []
    for x in plan:
        name, length = x if isinstance(x, tuple) else (None, x)
        if name is None:
            n += 1
        out.append({"name": name or str(n), "start": f"{t // 60:02d}:{t % 60:02d}",
                    "end": f"{(t + length) // 60:02d}:{(t + length) % 60:02d}", "break": name is not None})
        t += length
    return out


PRESETS = [
    {"name": "Pre-primary", "levels": ["pre_primary"], "days": 5,
     "periods": _day("08:20", [30, 30, ("Break", 10), 30, 30, ("Break", 20), 30])},
    {"name": "Primary", "levels": ["primary"], "days": 5,
     "periods": _day("08:20", [35, 35, ("Break", 20), 35, 35, ("Break", 30), 35, 35, ("Lunch", 70), 35])},
    {"name": "Junior and senior", "levels": ["junior", "senior", "legacy"], "days": 5,
     "periods": _day("08:20", [40, 40, ("Break", 10), 40, 40, ("Break", 30), 40, 40, ("Lunch", 60), 40, 40])},
]
