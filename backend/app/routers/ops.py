"""School operations: transport, boarding, library, stores and pocket money."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import STAFF, Ctx, require
from ..models import (BedAllocation, Book, Dormitory, Learner, LearnerOptionalItem, LearnerRoute, Loan, Route,
                      RouteStop, StockItem, StockMovement, Supplier, Vehicle, VoteHead, WalletTxn)
from ..services import invoicing, ledger, messaging
from ..services import wallet as pocket
from ..util import audit, kes

router = APIRouter(prefix="/api/ops", tags=["operations"])

OPS = ("director", "principal", "deputy", "bursar", "staff")
STORES = ("director", "principal", "bursar", "staff")


def _err(exc: Exception):
    raise HTTPException(409 if isinstance(exc, ledger.PeriodClosed) else 422, str(exc))


def _optional_item(ctx: Ctx, learner_id: int, code: str, on: bool) -> None:
    vh = ctx.db.scalar(select(VoteHead).where(VoteHead.tenant_id == ctx.tenant_id, VoteHead.code == code))
    if vh is None:
        return
    row = ctx.db.scalar(select(LearnerOptionalItem).where(LearnerOptionalItem.learner_id == learner_id,
                                                          LearnerOptionalItem.vote_head_id == vh.id))
    if on and row is None:
        ctx.db.add(LearnerOptionalItem(tenant_id=ctx.tenant_id, learner_id=learner_id, vote_head_id=vh.id))
    elif not on and row is not None:
        ctx.db.delete(row)


def _learner_brief(l: Learner) -> dict:
    return {"id": l.id, "name": l.full_name, "admission_no": l.admission_no,
            "grade": l.grade.name if l.grade else None, "stream": l.stream.name if l.stream else None}


# ================================================================== transport

class VehicleIn(BaseModel):
    reg_no: str = Field(min_length=3)
    name: str | None = None
    capacity: int = Field(33, ge=1, le=120)
    driver_name: str | None = None
    driver_phone: str | None = None
    insurance_expiry: date | None = None
    inspection_expiry: date | None = None


def vehicle_out(v: Vehicle) -> dict:
    soon = date.today() + timedelta(days=30)
    return {"id": v.id, "reg_no": v.reg_no, "name": v.name, "capacity": v.capacity, "driver_name": v.driver_name,
            "driver_phone": v.driver_phone, "insurance_expiry": v.insurance_expiry,
            "inspection_expiry": v.inspection_expiry,
            "alerts": [k for k, d in (("insurance", v.insurance_expiry), ("inspection", v.inspection_expiry))
                       if d and d <= soon]}


@router.get("/vehicles")
def vehicles(ctx: Ctx = Depends(require(*STAFF))):
    return [vehicle_out(v) for v in ctx.db.scalars(select(Vehicle).where(Vehicle.tenant_id == ctx.tenant_id)
                                                   .order_by(Vehicle.reg_no))]


@router.post("/vehicles")
def add_vehicle(body: VehicleIn, ctx: Ctx = Depends(require(*OPS))):
    v = Vehicle(tenant_id=ctx.tenant_id, **{**body.model_dump(), "reg_no": body.reg_no.upper()})
    ctx.db.add(v)
    ctx.db.commit()
    return vehicle_out(v)


@router.put("/vehicles/{vehicle_id}")
def update_vehicle(vehicle_id: int, body: VehicleIn, ctx: Ctx = Depends(require(*OPS))):
    v = ctx.get(Vehicle, vehicle_id)
    for k, val in body.model_dump().items():
        setattr(v, k, val)
    v.reg_no = v.reg_no.upper()
    ctx.db.commit()
    return vehicle_out(v)


class StopIn(BaseModel):
    name: str
    pickup_time: str | None = None
    fee_cents: int | None = Field(None, ge=0)
    lat: float | None = Field(None, ge=-5, le=5)  # Kenya lies between about 5 S and 5 N
    lng: float | None = Field(None, ge=33, le=42.5)


class RouteIn(BaseModel):
    name: str = Field(min_length=2)
    vehicle_id: int | None = None
    term_fee_cents: int = Field(0, ge=0)
    is_active: bool = True
    stops: list[StopIn] = []


def route_out(ctx: Ctx, r: Route) -> dict:
    riders = ctx.db.scalar(select(func.count()).select_from(LearnerRoute).where(LearnerRoute.route_id == r.id)) or 0
    return {"id": r.id, "name": r.name, "vehicle_id": r.vehicle_id,
            "vehicle": r.vehicle.reg_no if r.vehicle else None,
            "capacity": r.vehicle.capacity if r.vehicle else None, "term_fee_cents": r.term_fee_cents,
            "is_active": r.is_active, "riders": riders,
            "stops": [{"id": s.id, "name": s.name, "sequence": s.sequence, "pickup_time": s.pickup_time,
                       "fee_cents": s.fee_cents, "lat": s.lat, "lng": s.lng} for s in r.stops]}


@router.get("/routes")
def routes(ctx: Ctx = Depends(require(*STAFF))):
    return [route_out(ctx, r) for r in ctx.db.scalars(select(Route).where(Route.tenant_id == ctx.tenant_id)
                                                      .order_by(Route.name))]


def _save_stops(ctx: Ctx, r: Route, stops: list[StopIn]) -> None:
    keep = {s.name.strip().lower(): s for s in r.stops}
    new = []
    for i, s in enumerate(stops, start=1):
        existing = keep.pop(s.name.strip().lower(), None)  # keep ids so riders stay on their stop
        if (s.lat is None) != (s.lng is None):
            raise HTTPException(422, f"Give both latitude and longitude for {s.name.strip()}, or neither")
        if existing:
            existing.sequence, existing.pickup_time, existing.fee_cents = i, s.pickup_time, s.fee_cents
            existing.lat, existing.lng = s.lat, s.lng
            new.append(existing)
        else:
            new.append(RouteStop(name=s.name.strip(), sequence=i, pickup_time=s.pickup_time, fee_cents=s.fee_cents,
                                 lat=s.lat, lng=s.lng))
    r.stops = new


class HereIn(BaseModel):
    lat: float = Field(ge=-5, le=5)
    lng: float = Field(ge=33, le=42.5)


@router.put("/routes/{route_id}/stops/{stop_id}/location")
def stop_here(route_id: int, stop_id: int, body: HereIn, ctx: Ctx = Depends(require(*STAFF))):
    """Standing at the stop: save where it is from this phone, so parents see how near the bus is."""
    r = ctx.get(Route, route_id)
    stop = next((s for s in r.stops if s.id == stop_id), None)
    if stop is None:
        raise HTTPException(404, "No such stop on this route")
    stop.lat, stop.lng = round(body.lat, 5), round(body.lng, 5)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "route.stop_located", "route", r.id, stop=stop.name)
    ctx.db.commit()
    return {"ok": True}


@router.post("/routes")
def add_route(body: RouteIn, ctx: Ctx = Depends(require(*OPS))):
    if body.vehicle_id:
        ctx.get(Vehicle, body.vehicle_id)
    r = Route(tenant_id=ctx.tenant_id, name=body.name, vehicle_id=body.vehicle_id,
              term_fee_cents=body.term_fee_cents, is_active=body.is_active)
    _save_stops(ctx, r, body.stops)
    ctx.db.add(r)
    ctx.db.commit()
    return route_out(ctx, r)


@router.put("/routes/{route_id}")
def update_route(route_id: int, body: RouteIn, ctx: Ctx = Depends(require(*OPS))):
    r = ctx.get(Route, route_id)
    if body.vehicle_id:
        ctx.get(Vehicle, body.vehicle_id)
    r.name, r.vehicle_id, r.term_fee_cents, r.is_active = body.name, body.vehicle_id, body.term_fee_cents, body.is_active
    _save_stops(ctx, r, body.stops)
    ctx.db.commit()
    return route_out(ctx, r)


class AssignRouteIn(BaseModel):
    learner_id: int
    route_id: int | None = None  # None = take the learner off transport
    stop_id: int | None = None
    direction: str = Field("both", pattern="^(both|morning|evening)$")


@router.post("/routes/assign")
def assign_route(body: AssignRouteIn, ctx: Ctx = Depends(require(*OPS))):
    """Put a learner on a route. Transport is billed from the next invoice run at the route or stop fee."""
    l = ctx.get(Learner, body.learner_id)
    current = ctx.db.scalar(select(LearnerRoute).where(LearnerRoute.learner_id == l.id))
    if body.route_id is None:
        if current:
            ctx.db.delete(current)
        _optional_item(ctx, l.id, "TRN", False)
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "transport.removed", "learner", l.id)
        ctx.db.commit()
        return {"ok": True, "route": None}
    r = ctx.get(Route, body.route_id)
    if body.stop_id and body.stop_id not in {s.id for s in r.stops}:
        raise HTTPException(422, "That stop is not on this route")
    riders = ctx.db.scalar(select(func.count()).select_from(LearnerRoute).where(
        LearnerRoute.route_id == r.id, LearnerRoute.learner_id != l.id)) or 0
    if r.vehicle and riders >= r.vehicle.capacity:
        raise HTTPException(409, f"{r.name} is full ({r.vehicle.capacity} seats on {r.vehicle.reg_no})")
    if current is None:
        current = LearnerRoute(tenant_id=ctx.tenant_id, learner_id=l.id, route_id=r.id)
        ctx.db.add(current)
    current.route_id, current.stop_id, current.direction = r.id, body.stop_id, body.direction
    _optional_item(ctx, l.id, "TRN", True)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "transport.assigned", "learner", l.id, route=r.name)
    ctx.db.commit()
    return {"ok": True, "route": r.name}


@router.get("/routes/{route_id}/manifest")
def manifest(route_id: int, ctx: Ctx = Depends(require(*STAFF))):
    r = ctx.get(Route, route_id)
    rows = ctx.db.execute(select(LearnerRoute, Learner).join(Learner, Learner.id == LearnerRoute.learner_id).where(
        LearnerRoute.route_id == r.id, Learner.status == "active")).all()
    stops = {s.id: s for s in r.stops}
    out = []
    for lr, l in rows:
        s = stops.get(lr.stop_id)
        phones = messaging.guardian_phones(ctx.db, l.id, primary_only=True)
        out.append({**_learner_brief(l), "stop": s.name if s else None, "sequence": s.sequence if s else 999,
                    "pickup_time": s.pickup_time if s else None, "direction": lr.direction,
                    "guardian_phone": phones[0] if phones else None})
    out.sort(key=lambda x: (x["sequence"], x["name"]))
    return {"route": route_out(ctx, r), "driver": r.vehicle.driver_name if r.vehicle else None,
            "driver_phone": r.vehicle.driver_phone if r.vehicle else None, "learners": out}


@router.get("/learners/{learner_id}/transport")
def learner_transport(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    l = ctx.get(Learner, learner_id)
    lr = ctx.db.scalar(select(LearnerRoute).where(LearnerRoute.learner_id == l.id))
    if lr is None:
        return None
    r = ctx.db.get(Route, lr.route_id)
    s = ctx.db.get(RouteStop, lr.stop_id) if lr.stop_id else None
    return {"route_id": r.id, "route": r.name, "stop_id": lr.stop_id, "stop": s.name if s else None,
            "direction": lr.direction, "fee_cents": invoicing._route_fee(ctx.db, l.id)}


class RouteSmsIn(BaseModel):
    message: str = Field(min_length=5, max_length=320)


@router.post("/routes/{route_id}/sms")
def route_sms(route_id: int, body: RouteSmsIn, ctx: Ctx = Depends(require(*OPS))):
    """Tell every family on a route at once: 'Bus 2 is running 30 minutes late'."""
    r = ctx.get(Route, route_id)
    ids = ctx.db.scalars(select(LearnerRoute.learner_id).where(LearnerRoute.route_id == r.id)).all()
    sent = set()
    for lid in ids:
        for phone in messaging.guardian_phones(ctx.db, lid, primary_only=True):
            if phone not in sent:
                messaging.send(ctx.db, ctx.tenant_id, phone, f"{ctx.tenant.name}: {body.message}", kind="transport",
                               learner_id=lid)
                sent.add(phone)
    ctx.db.commit()
    return {"sent": len(sent)}


# ================================================================== boarding

class DormIn(BaseModel):
    name: str
    gender: str | None = Field(None, pattern="^(M|F|mixed)$")
    capacity: int = Field(40, ge=1, le=1000)
    patron: str | None = None


def _occupants(ctx: Ctx, dorm_id: int):
    return ctx.db.execute(select(BedAllocation, Learner).join(Learner, Learner.id == BedAllocation.learner_id).where(
        BedAllocation.dormitory_id == dorm_id, BedAllocation.to_date.is_(None))).all()


@router.get("/dormitories")
def dormitories(ctx: Ctx = Depends(require(*STAFF))):
    out = []
    for d in ctx.db.scalars(select(Dormitory).where(Dormitory.tenant_id == ctx.tenant_id).order_by(Dormitory.name)):
        occ = _occupants(ctx, d.id)
        out.append({"id": d.id, "name": d.name, "gender": d.gender, "capacity": d.capacity, "patron": d.patron,
                    "occupied": len(occ), "free": d.capacity - len(occ),
                    "learners": [{**_learner_brief(l), "bed_no": a.bed_no, "allocation_id": a.id,
                                  "from_date": a.from_date} for a, l in sorted(occ, key=lambda x: x[1].first_name)]})
    return out


@router.post("/dormitories")
def add_dorm(body: DormIn, ctx: Ctx = Depends(require(*OPS))):
    d = Dormitory(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(d)
    ctx.db.commit()
    return {"id": d.id}


@router.put("/dormitories/{dorm_id}")
def update_dorm(dorm_id: int, body: DormIn, ctx: Ctx = Depends(require(*OPS))):
    d = ctx.get(Dormitory, dorm_id)
    for k, v in body.model_dump().items():
        setattr(d, k, v)
    ctx.db.commit()
    return {"ok": True}


class AllocateIn(BaseModel):
    learner_id: int
    dormitory_id: int
    bed_no: str | None = None


@router.post("/beds/allocate")
def allocate_bed(body: AllocateIn, ctx: Ctx = Depends(require(*OPS))):
    """Makes the learner a boarder: boarding fees are billed from the next invoice run."""
    l = ctx.get(Learner, body.learner_id)
    d = ctx.get(Dormitory, body.dormitory_id)
    if d.gender in ("M", "F") and l.gender and l.gender != d.gender:
        raise HTTPException(422, f"{d.name} is a {'boys' if d.gender == 'M' else 'girls'} dormitory")
    occ = _occupants(ctx, d.id)
    if len([1 for a, x in occ if x.id != l.id]) >= d.capacity:
        raise HTTPException(409, f"{d.name} is full")
    if body.bed_no and any(a.bed_no == body.bed_no and x.id != l.id for a, x in occ):
        raise HTTPException(409, f"Bed {body.bed_no} in {d.name} is taken")
    for a in ctx.db.scalars(select(BedAllocation).where(BedAllocation.learner_id == l.id,
                                                        BedAllocation.to_date.is_(None))):
        a.to_date = date.today()  # moving dorms closes the old allocation
    ctx.db.add(BedAllocation(tenant_id=ctx.tenant_id, dormitory_id=d.id, learner_id=l.id, bed_no=body.bed_no,
                             from_date=date.today()))
    l.is_boarder = True
    _optional_item(ctx, l.id, "BRD", True)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "boarding.allocated", "learner", l.id, dorm=d.name, bed=body.bed_no)
    ctx.db.commit()
    return {"ok": True}


@router.post("/beds/{allocation_id}/release")
def release_bed(allocation_id: int, ctx: Ctx = Depends(require(*OPS))):
    a = ctx.get(BedAllocation, allocation_id)
    if a.to_date:
        raise HTTPException(409, "Already released")
    a.to_date = date.today()
    l = ctx.db.get(Learner, a.learner_id)
    l.is_boarder = False
    _optional_item(ctx, l.id, "BRD", False)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "boarding.released", "learner", l.id)
    ctx.db.commit()
    return {"ok": True}


# ================================================================== library

class BookIn(BaseModel):
    title: str = Field(min_length=1)
    author: str | None = None
    isbn: str | None = None
    category: str | None = None
    copies: int = Field(1, ge=0, le=10000)


def _on_loan(ctx: Ctx) -> dict[int, int]:
    return dict(ctx.db.execute(select(Loan.book_id, func.count()).where(
        Loan.tenant_id == ctx.tenant_id, Loan.returned_on.is_(None)).group_by(Loan.book_id)).all())


@router.get("/books")
def books(q: str | None = None, ctx: Ctx = Depends(require(*STAFF))):
    stmt = select(Book).where(Book.tenant_id == ctx.tenant_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Book.title.ilike(like) | Book.author.ilike(like) | (Book.isbn == q.strip()))
    out_count = _on_loan(ctx)
    return [{"id": b.id, "title": b.title, "author": b.author, "isbn": b.isbn, "category": b.category,
             "copies": b.copies, "on_loan": out_count.get(b.id, 0), "available": b.copies - out_count.get(b.id, 0)}
            for b in ctx.db.scalars(stmt.order_by(Book.title).limit(500))]


@router.post("/books")
def add_book(body: BookIn, ctx: Ctx = Depends(require(*STAFF))):
    if body.isbn:
        existing = ctx.db.scalar(select(Book).where(Book.tenant_id == ctx.tenant_id, Book.isbn == body.isbn))
        if existing:  # same ISBN: add copies instead of a duplicate title
            existing.copies += body.copies
            ctx.db.commit()
            return {"id": existing.id, "copies": existing.copies}
    b = Book(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(b)
    ctx.db.commit()
    return {"id": b.id, "copies": b.copies}


@router.put("/books/{book_id}")
def update_book(book_id: int, body: BookIn, ctx: Ctx = Depends(require(*STAFF))):
    b = ctx.get(Book, book_id)
    if body.copies < _on_loan(ctx).get(b.id, 0):
        raise HTTPException(422, "More copies are on loan than that")
    for k, v in body.model_dump().items():
        setattr(b, k, v)
    ctx.db.commit()
    return {"ok": True}


class LoanIn(BaseModel):
    book_id: int
    learner_id: int | None = None
    borrower_name: str | None = None
    days: int = Field(14, ge=1, le=180)


def _fine_rate(ctx: Ctx) -> int:
    return int((ctx.tenant.settings or {}).get("library_fine_cents_per_day") or 1000)


def loan_out(ctx: Ctx, ln: Loan) -> dict:
    today = date.today()
    late = max(((ln.returned_on or today) - ln.due_on).days, 0)
    return {"id": ln.id, "book_id": ln.book_id, "title": ln.book.title, "learner_id": ln.learner_id,
            "borrower": ln.borrower_name, "issued_on": ln.issued_on, "due_on": ln.due_on,
            "returned_on": ln.returned_on, "days_late": late,
            "fine_cents": ln.fine_cents if ln.returned_on else late * _fine_rate(ctx),
            "fine_invoice_id": ln.fine_invoice_id, "overdue": ln.returned_on is None and ln.due_on < today}


@router.post("/loans")
def issue_book(body: LoanIn, ctx: Ctx = Depends(require(*STAFF))):
    b = ctx.get(Book, body.book_id)
    if b.copies - _on_loan(ctx).get(b.id, 0) <= 0:
        raise HTTPException(409, f"All copies of '{b.title}' are out")
    name = body.borrower_name
    if body.learner_id:
        l = ctx.get(Learner, body.learner_id)
        name = f"{l.full_name} ({l.admission_no})"
        open_loans = ctx.db.scalar(select(func.count()).where(Loan.learner_id == l.id, Loan.returned_on.is_(None)))
        limit = int((ctx.tenant.settings or {}).get("library_max_loans") or 3)
        if open_loans >= limit:
            raise HTTPException(409, f"{l.first_name} already has {open_loans} books out (limit {limit})")
    if not name:
        raise HTTPException(422, "Who is borrowing the book?")
    ln = Loan(tenant_id=ctx.tenant_id, book_id=b.id, learner_id=body.learner_id, borrower_name=name,
              issued_on=date.today(), due_on=date.today() + timedelta(days=body.days))
    ctx.db.add(ln)
    ctx.db.commit()
    return loan_out(ctx, ln)


@router.get("/loans")
def loans(status: str = "out", learner_id: int | None = None, ctx: Ctx = Depends(require(*STAFF))):
    q = select(Loan).where(Loan.tenant_id == ctx.tenant_id)
    if status == "out":
        q = q.where(Loan.returned_on.is_(None))
    elif status == "overdue":
        q = q.where(Loan.returned_on.is_(None), Loan.due_on < date.today())
    if learner_id:
        q = q.where(Loan.learner_id == learner_id)
    return [loan_out(ctx, ln) for ln in ctx.db.scalars(q.order_by(Loan.due_on).limit(500))]


class ReturnIn(BaseModel):
    bill_fine: bool = True
    waive: bool = False


@router.post("/loans/{loan_id}/return")
def return_book(loan_id: int, body: ReturnIn, ctx: Ctx = Depends(require(*STAFF))):
    ln = ctx.get(Loan, loan_id)
    if ln.returned_on:
        raise HTTPException(409, "Already returned")
    ln.returned_on = date.today()
    late = max((ln.returned_on - ln.due_on).days, 0)
    ln.fine_cents = 0 if body.waive else late * _fine_rate(ctx)
    if ln.fine_cents and body.bill_fine and ln.learner_id:
        try:
            inv = invoicing.create_invoice(ctx.db, ctx.tenant_id, ln.learner_id,
                                           [(None, f"Library fine: '{ln.book.title}' {late} day(s) late",
                                             ln.fine_cents)], "adhoc", memo="Library fine")
        except ValueError as exc:
            _err(exc)
        ln.fine_invoice_id = inv.id
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "library.returned", "loan", ln.id, fine=ln.fine_cents,
          waived=body.waive)
    ctx.db.commit()
    return loan_out(ctx, ln)


@router.post("/loans/remind-overdue")
def remind_overdue(ctx: Ctx = Depends(require(*STAFF))):
    sent = 0
    for ln in ctx.db.scalars(select(Loan).where(Loan.tenant_id == ctx.tenant_id, Loan.returned_on.is_(None),
                                                Loan.due_on < date.today(), Loan.learner_id.is_not(None))):
        for phone in messaging.guardian_phones(ctx.db, ln.learner_id, primary_only=True):
            messaging.send(ctx.db, ctx.tenant_id, phone,
                           f"{ctx.tenant.name}: the library book '{ln.book.title}' borrowed by "
                           f"{ln.borrower_name.split(' (')[0]} was due on {ln.due_on:%d %b}. Please return it.",
                           kind="library", learner_id=ln.learner_id)
            sent += 1
    ctx.db.commit()
    return {"sent": sent}


# ================================================================== stores

class StockItemIn(BaseModel):
    name: str = Field(min_length=2)
    unit: str = "pcs"
    category: str | None = None
    expense_account: str = "5100"
    reorder_level: float = Field(0, ge=0)
    is_active: bool = True


def item_out(i: StockItem) -> dict:
    return {"id": i.id, "name": i.name, "unit": i.unit, "category": i.category, "expense_account": i.expense_account,
            "reorder_level": i.reorder_level, "qty_on_hand": round(i.qty_on_hand, 3), "value_cents": i.value_cents,
            "avg_cost_cents": round(i.value_cents / i.qty_on_hand) if i.qty_on_hand > 0 else 0,
            "low": i.is_active and i.qty_on_hand <= i.reorder_level, "is_active": i.is_active}


@router.get("/stock")
def stock(ctx: Ctx = Depends(require(*STAFF))):
    return [item_out(i) for i in ctx.db.scalars(select(StockItem).where(StockItem.tenant_id == ctx.tenant_id)
                                                .order_by(StockItem.name))]


def _check_expense(ctx: Ctx, code: str) -> None:
    try:
        acct = ledger.account(ctx.db, ctx.tenant_id, code)
    except ValueError as exc:
        _err(exc)
    if acct.type != "expense":
        raise HTTPException(422, f"{code} is not an expense account")


@router.post("/stock")
def add_item(body: StockItemIn, ctx: Ctx = Depends(require(*STORES))):
    _check_expense(ctx, body.expense_account)
    i = StockItem(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(i)
    ctx.db.commit()
    return item_out(i)


@router.put("/stock/{item_id}")
def update_item(item_id: int, body: StockItemIn, ctx: Ctx = Depends(require(*STORES))):
    _check_expense(ctx, body.expense_account)
    i = ctx.get(StockItem, item_id)
    for k, v in body.model_dump().items():
        setattr(i, k, v)
    ctx.db.commit()
    return item_out(i)


class ReceiveIn(BaseModel):
    qty: float = Field(gt=0)
    total_cost_cents: int = Field(ge=0)
    supplier_id: int | None = None  # on credit: raises a supplier bill
    paid_from: str | None = Field(None, pattern="^(cash|petty_cash|mpesa|bank)$")  # bought for cash
    supplier_ref: str | None = None
    note: str | None = None
    move_date: date | None = None


class IssueIn(BaseModel):
    qty: float = Field(gt=0)
    issued_to: str = Field(min_length=2)  # kitchen, Grade 7 lab, dorm…
    vote_head_id: int | None = None
    note: str | None = None
    move_date: date | None = None


class CountIn(BaseModel):
    counted_qty: float = Field(ge=0)
    note: str | None = None


def _move(ctx: Ctx, i: StockItem, kind: str, qty: float, value: int, **kw) -> StockMovement:
    m = StockMovement(tenant_id=ctx.tenant_id, item_id=i.id, kind=kind, qty=qty, value_cents=value,
                      created_by=ctx.user.id, **kw)
    ctx.db.add(m)
    i.qty_on_hand = round(i.qty_on_hand + qty, 6)
    i.value_cents += value
    ctx.db.flush()
    return m


@router.post("/stock/{item_id}/receive")
def receive(item_id: int, body: ReceiveIn, ctx: Ctx = Depends(require(*STORES))):
    i = ctx.get(StockItem, item_id, lock=True)
    when = body.move_date or date.today()
    if bool(body.supplier_id) == bool(body.paid_from):
        raise HTTPException(422, "Either pick the supplier (on credit) or say how it was paid for, not both")
    bill_id = None
    try:
        if body.supplier_id:
            from .accounting import BillIn, create_bill
            ctx.get(Supplier, body.supplier_id)
            bill = create_bill(ctx, BillIn(supplier_id=body.supplier_id, supplier_ref=body.supplier_ref,
                                           description=f"{body.qty:g} {i.unit} {i.name}", account_code="1040",
                                           bill_date=when, amount_cents=body.total_cost_cents))
            bill_id = bill.id
        else:
            ledger.ensure_cash(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.paid_from], body.total_cost_cents)
            ledger.post(ctx.db, ctx.tenant_id, when, f"Stores: {body.qty:g} {i.unit} {i.name} (cash)", "stock", i.id,
                        [(ledger.account(ctx.db, ctx.tenant_id, "1040"), body.total_cost_cents, 0),
                         (ledger.account(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.paid_from]), 0,
                          body.total_cost_cents)])
    except ValueError as exc:
        _err(exc)
    _move(ctx, i, "receive", body.qty, body.total_cost_cents, supplier_id=body.supplier_id, bill_id=bill_id,
          move_date=when, note=body.note)
    ctx.db.commit()
    return item_out(i)


@router.post("/stock/{item_id}/issue")
def issue(item_id: int, body: IssueIn, ctx: Ctx = Depends(require(*STORES))):
    i = ctx.get(StockItem, item_id, lock=True)
    if body.qty > i.qty_on_hand + 1e-9:
        raise HTTPException(422, f"Only {i.qty_on_hand:g} {i.unit} in store")
    if body.vote_head_id:
        ctx.get(VoteHead, body.vote_head_id)
    # weighted average cost; the last unit out takes whatever value is left so rounding never strands cents
    value = i.value_cents if abs(body.qty - i.qty_on_hand) < 1e-9 else round(i.value_cents * body.qty / i.qty_on_hand)
    when = body.move_date or date.today()
    try:
        if value:
            ledger.post(ctx.db, ctx.tenant_id, when, f"Issued {body.qty:g} {i.unit} {i.name} to {body.issued_to}",
                        "stock", i.id, [(ledger.account(ctx.db, ctx.tenant_id, i.expense_account), value, 0),
                                        (ledger.account(ctx.db, ctx.tenant_id, "1040"), 0, value)])
    except ValueError as exc:
        _err(exc)
    _move(ctx, i, "issue", -body.qty, -value, issued_to=body.issued_to, vote_head_id=body.vote_head_id,
          move_date=when, note=body.note)
    ctx.db.commit()
    return item_out(i)


@router.post("/stock/{item_id}/count")
def stock_count(item_id: int, body: CountIn, ctx: Ctx = Depends(require(*STORES))):
    """Record a physical count. The difference is written off (or back) at average cost."""
    i = ctx.get(StockItem, item_id, lock=True)
    diff = round(body.counted_qty - i.qty_on_hand, 6)
    if abs(diff) < 1e-9:
        return item_out(i)
    avg = i.value_cents / i.qty_on_hand if i.qty_on_hand > 0 else 0
    value = -i.value_cents if body.counted_qty == 0 else round(diff * avg)
    try:
        if value:
            inv, loss = ledger.account(ctx.db, ctx.tenant_id, "1040"), ledger.account(ctx.db, ctx.tenant_id, "5190")
            lines = [(inv, value, 0), (loss, 0, value)] if value > 0 else [(loss, -value, 0), (inv, 0, -value)]
            ledger.post(ctx.db, ctx.tenant_id, date.today(), f"Stock count {i.name}: {diff:+g} {i.unit}", "stock",
                        i.id, lines)
    except ValueError as exc:
        _err(exc)
    _move(ctx, i, "adjust", diff, value, move_date=date.today(), note=body.note or "Stock count")
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "stock.counted", "stock_item", i.id, diff=diff, value=value)
    ctx.db.commit()
    return item_out(i)


@router.get("/stock/{item_id}/movements")
def movements(item_id: int, ctx: Ctx = Depends(require(*STAFF))):
    i = ctx.get(StockItem, item_id)
    return {"item": item_out(i), "movements": [
        {"id": m.id, "kind": m.kind, "qty": m.qty, "value_cents": m.value_cents, "issued_to": m.issued_to,
         "move_date": m.move_date, "note": m.note}
        for m in ctx.db.scalars(select(StockMovement).where(StockMovement.item_id == i.id)
                                .order_by(StockMovement.move_date.desc(), StockMovement.id.desc()).limit(300))]}


# ================================================================== pocket money

class WalletIn(BaseModel):
    learner_id: int
    kind: str = Field(pattern="^(deposit|spend|withdraw)$")
    amount_cents: int = Field(gt=0)
    method: str = Field("cash", pattern="^(cash|mpesa|bank)$")
    reference: str | None = None
    note: str | None = None


@router.post("/wallet")
def wallet_txn(body: WalletIn, ctx: Ctx = Depends(require(*STORES))):
    """Deposit: Dr cash, Cr pocket money held. Spend at the tuck shop: Dr pocket money, Cr canteen sales.
    Withdraw (cash handed to the learner): Dr pocket money, Cr cash."""
    l = ctx.get(Learner, body.learner_id)
    ctx.db.scalar(select(Learner.id).where(Learner.id == l.id).with_for_update())  # two tills, one balance
    today, amt = date.today(), body.amount_cents
    if body.kind == "deposit":
        ref = (body.reference or "").strip() or None
        try:
            if body.method == "mpesa" and ref:
                _t, created = pocket.from_mpesa(ctx.db, l, amt, ref, body.note, ctx.user.id)
                if not created:
                    raise HTTPException(409, f"{ref} was already received as pocket money")
            else:
                pocket.deposit(ctx.db, l, amt, body.method, ref, body.note, ctx.user.id)
        except ValueError as exc:
            _err(exc)
        ctx.db.commit()
        return {"balance_cents": pocket.balance(ctx.db, l.id)}
    bal = pocket.balance(ctx.db, l.id)
    if amt > bal:
        raise HTTPException(422, f"{l.first_name} only has {kes(bal)}")
    limit = (ctx.tenant.settings or {}).get("wallet_daily_limit_cents")
    if body.kind == "spend" and limit:
        spent = -int(ctx.db.scalar(select(func.coalesce(func.sum(WalletTxn.amount_cents), 0)).where(
            WalletTxn.learner_id == l.id, WalletTxn.kind == "spend", WalletTxn.txn_date == today)) or 0)
        if spent + amt > int(limit):
            raise HTTPException(422, f"Daily spending limit is {kes(int(limit))}; {kes(spent)} spent today")
    held = ledger.account(ctx.db, ctx.tenant_id, "2300")
    t = WalletTxn(tenant_id=ctx.tenant_id, learner_id=l.id, kind=body.kind, amount_cents=-amt, method=body.method,
                  reference=body.reference, note=body.note, txn_date=today, created_by=ctx.user.id)
    ctx.db.add(t)
    ctx.db.flush()
    try:
        if body.kind == "withdraw":
            to = ledger.account(ctx.db, ctx.tenant_id, ledger.PAY_ACCOUNT[body.method])
            ledger.ensure_cash(ctx.db, ctx.tenant_id, to.code, amt)
        else:
            to = ledger.account(ctx.db, ctx.tenant_id, "4R01")
        ledger.post(ctx.db, ctx.tenant_id, today, f"Pocket money {body.kind}: {l.full_name}", "wallet", t.id,
                    [(held, amt, 0), (to, 0, amt)])
    except ValueError as exc:
        _err(exc)
    ctx.db.commit()
    return {"balance_cents": pocket.balance(ctx.db, l.id)}


@router.get("/wallet/{learner_id}")
def wallet(learner_id: int, ctx: Ctx = Depends(require(*STAFF))):
    l = ctx.get(Learner, learner_id)
    return {"learner": _learner_brief(l), "balance_cents": pocket.balance(ctx.db, l.id), "txns": [
        {"id": t.id, "kind": t.kind, "amount_cents": t.amount_cents, "method": t.method, "note": t.note,
         "reference": t.reference, "txn_date": t.txn_date, "created_at": t.created_at}
        for t in ctx.db.scalars(select(WalletTxn).where(WalletTxn.learner_id == l.id)
                                .order_by(WalletTxn.id.desc()).limit(200))]}


@router.get("/wallets")
def wallets(ctx: Ctx = Depends(require(*STAFF))):
    rows = ctx.db.execute(select(Learner, func.sum(WalletTxn.amount_cents)).join(
        WalletTxn, WalletTxn.learner_id == Learner.id).where(Learner.tenant_id == ctx.tenant_id)
        .group_by(Learner.id).order_by(Learner.first_name)).all()
    items = [{**_learner_brief(l), "balance_cents": int(b)} for l, b in rows]
    return {"items": items, "total_held_cents": sum(i["balance_cents"] for i in items),
            "ledger_cents": -ledger.balance_of(ctx.db, ctx.tenant_id, "2300")}
