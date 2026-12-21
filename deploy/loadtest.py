"""A load test: many staff and parents using one school at once. Run it against a test server, never production.

    python deploy/loadtest.py --base http://localhost:8000 --users 50 --seconds 60 \
        --staff 0700000001:demo1234 --parent 0722000001

Each virtual user signs in once, then keeps opening the pages people use most (dashboard, learners, payments,
fees, attendance; the parent home) with a short pause between them, like a person does. Prints requests a
second, the slowest pages, error counts, and p50/p95/p99 response times. Needs only httpx (an API dependency).
The parent needs an SMS code, so it only works against a server with ELIMU_DEBUG=true (the code comes back).
"""
import argparse
import random
import statistics
import threading
import time
from collections import defaultdict

import httpx

STAFF_PAGES = ["/api/dashboard", "/api/learners?limit=50", "/api/payments?limit=50", "/api/auth/me",
               "/api/attendance/summary", "/api/fees/arrears", "/api/audit?limit=50", "/api/setup/grades"]
PARENT_PAGES = ["/api/parent/children", "/api/parent/notices", "/api/auth/me"]


def sign_in_staff(c: httpx.Client, ident: str, password: str) -> str:
    r = c.post("/api/auth/login", json={"identifier": ident, "password": password})
    r.raise_for_status()
    body = r.json()
    if "token" in body:
        return body["token"]
    m = body["memberships"][0]["membership_id"]
    return c.post(f"/api/auth/use/{m}", headers={"Authorization": f"Bearer {body['pick_token']}"}).json()["token"]


def sign_in_parent(c: httpx.Client, phone: str) -> str:
    code = c.post("/api/auth/otp/request", json={"phone": phone}).json().get("debug_code")
    if not code:
        raise SystemExit("The parent sign-in needs a server with ELIMU_DEBUG=true")
    body = c.post("/api/auth/otp/verify", json={"phone": phone, "code": code}).json()
    return body["token"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--users", type=int, default=50)
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--think", type=float, default=1.0, help="average pause between pages, in seconds")
    ap.add_argument("--staff", default="0700000001:demo1234")
    ap.add_argument("--parent", default="0722000001")
    a = ap.parse_args()

    with httpx.Client(base_url=a.base, timeout=30) as c:
        staff_token = sign_in_staff(c, *a.staff.split(":", 1))
        parent_token = sign_in_parent(c, a.parent) if a.parent else None
        for pages, token in ((STAFF_PAGES, staff_token), (PARENT_PAGES, parent_token)):
            for p in list(pages):  # leave out pages this server does not have
                if token and c.get(p, headers={"Authorization": f"Bearer {token}"}).status_code == 404:
                    print(f"skipping {p}: not on this server")
                    pages.remove(p)

    times: dict[str, list[float]] = defaultdict(list)
    errors: dict[str, int] = defaultdict(int)
    lock, stop = threading.Lock(), time.monotonic() + a.seconds

    def user(n: int) -> None:
        parent = parent_token and n % 4 == 3  # one in four is a parent on a phone
        pages, token = (PARENT_PAGES, parent_token) if parent else (STAFF_PAGES, staff_token)
        with httpx.Client(base_url=a.base, timeout=30, headers={"Authorization": f"Bearer {token}"}) as c:
            while time.monotonic() < stop:
                page = random.choice(pages)
                t0 = time.perf_counter()
                try:
                    r = c.get(page)
                    ok = r.status_code < 400
                except httpx.HTTPError:
                    ok = False
                dt = time.perf_counter() - t0
                with lock:
                    times[page].append(dt)
                    if not ok:
                        errors[page] += 1
                time.sleep(random.expovariate(1 / a.think) if a.think > 0 else 0)

    started = time.monotonic()
    threads = [threading.Thread(target=user, args=(i,)) for i in range(a.users)]
    for t in threads:
        t.start()
        time.sleep(0.02)  # ramp up rather than all at once
    for t in threads:
        t.join()
    took = time.monotonic() - started

    every = sorted(x for v in times.values() for x in v)
    if not every:
        raise SystemExit("No requests were made")
    q = lambda p: every[min(len(every) - 1, int(len(every) * p))] * 1000  # noqa: E731
    total, failed = len(every), sum(errors.values())
    print(f"{a.users} users for {took:.0f}s: {total} requests, {total / took:.1f}/s, {failed} errors "
          f"({failed / total:.2%})")
    print(f"response time ms: p50 {q(.5):.0f}  p95 {q(.95):.0f}  p99 {q(.99):.0f}  max {every[-1] * 1000:.0f}")
    print("slowest pages (p95 ms, requests, errors):")
    for page, v in sorted(times.items(), key=lambda kv: -sorted(kv[1])[int(len(kv[1]) * .95) - 1 if kv[1] else 0]):
        v = sorted(v)
        print(f"  {v[max(0, int(len(v) * .95) - 1)] * 1000:6.0f}  {len(v):6d}  {errors[page]:4d}  {page}"
              f"  (median {statistics.median(v) * 1000:.0f})")


if __name__ == "__main__":
    main()
