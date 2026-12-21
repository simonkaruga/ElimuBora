"""The school's brand (logo and colour) and its free public website: about, highlights, contacts, news and a link
to apply online. The website is off until the head publishes it."""
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ADMIN, Ctx, require
from ..models import SchoolLogo, SitePost, Tenant
from ..services import antivirus
from ..services.files import PHOTO_TYPES
from ..util import audit, now
from .admissions import _settings as admission_settings

router = APIRouter(prefix="/api/site", tags=["school website"])
public = APIRouter(prefix="/api/public/schools", tags=["school website"])

LOGO_MAX = 300 * 1024
COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


def logo_url(db: Session, t: Tenant) -> str | None:
    at = db.scalar(select(SchoolLogo.updated_at).where(SchoolLogo.tenant_id == t.id))
    return f"/api/public/schools/{t.slug}/logo?v={int(at.timestamp())}" if at else None


def brand(db: Session, t: Tenant) -> dict:
    """For the signed-in portal: the school's colour and logo, if it set them."""
    return {"slug": t.slug, "brand_colour": (t.settings or {}).get("brand_colour"), "logo": logo_url(db, t)}


def _website(t: Tenant) -> dict:
    w = (t.settings or {}).get("website") or {}
    return {"published": bool(w.get("published")), "motto": w.get("motto") or "", "about": w.get("about") or "",
            "highlights": list(w.get("highlights") or [])}


def _post(p: SitePost) -> dict:
    return {"id": p.id, "title": p.title, "body": p.body, "published": p.published, "created_at": p.created_at}


def _read_logo(up: UploadFile) -> tuple[str, bytes]:
    data = up.file.read(LOGO_MAX + 1)
    if len(data) > LOGO_MAX:
        raise HTTPException(413, "The logo is too large (300 KB at most). The page shrinks it before sending.")
    for ctype, magic in PHOTO_TYPES.items():
        if data.startswith(magic) and (ctype != "image/webp" or data[8:12] == b"WEBP"):
            antivirus.check("The logo", data)
            return ctype, data
    raise HTTPException(422, "Use a PNG, JPG or WebP logo")


# ------------------------------------------------------------------------------------------- the head's

@router.get("")
def overview(ctx: Ctx = Depends(require(*ADMIN))):
    posts = ctx.db.scalars(select(SitePost).where(SitePost.tenant_id == ctx.tenant_id)
                           .order_by(SitePost.created_at.desc(), SitePost.id.desc()).limit(100)).all()
    return {**brand(ctx.db, ctx.tenant), "website": _website(ctx.tenant), "posts": [_post(p) for p in posts],
            "admissions_open": admission_settings(ctx.tenant)["open"]}


class BrandIn(BaseModel):
    brand_colour: str | None = Field(None, max_length=7)


@router.put("/brand")
def set_brand(body: BrandIn, ctx: Ctx = Depends(require(*ADMIN))):
    colour = (body.brand_colour or "").strip() or None
    if colour and not COLOUR.match(colour):
        raise HTTPException(422, "Give the colour as # and six hex digits, like #1d4ed8")
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "brand_colour": colour.lower() if colour else None}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.brand", "tenant", ctx.tenant_id, colour=colour)
    ctx.db.commit()
    return brand(ctx.db, ctx.tenant)


@router.put("/logo")
def put_logo(file: UploadFile = File(...), ctx: Ctx = Depends(require(*ADMIN))):
    ctype, data = _read_logo(file)
    logo = ctx.db.scalar(select(SchoolLogo).where(SchoolLogo.tenant_id == ctx.tenant_id).with_for_update())
    if logo is None:
        logo = SchoolLogo(tenant_id=ctx.tenant_id)
        ctx.db.add(logo)
    logo.content_type, logo.size, logo.data, logo.uploaded_by, logo.updated_at = (
        ctype, len(data), data, ctx.user.id, now())
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.logo", "tenant", ctx.tenant_id, size=len(data))
    try:
        ctx.db.commit()
    except IntegrityError:  # two uploads at once: the other one won
        ctx.db.rollback()
        raise HTTPException(409, "Someone else just changed the logo. Try again.")
    return brand(ctx.db, ctx.tenant)


@router.delete("/logo")
def delete_logo(ctx: Ctx = Depends(require(*ADMIN))):
    logo = ctx.db.scalar(select(SchoolLogo).where(SchoolLogo.tenant_id == ctx.tenant_id))
    if logo:
        ctx.db.delete(logo)
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.logo_removed", "tenant", ctx.tenant_id)
        ctx.db.commit()
    return brand(ctx.db, ctx.tenant)


class WebsiteIn(BaseModel):
    published: bool = False
    motto: str = Field("", max_length=160)
    about: str = Field("", max_length=4000)
    highlights: list[str] = Field(default_factory=list, max_length=8)


@router.put("/website")
def set_website(body: WebsiteIn, ctx: Ctx = Depends(require(*ADMIN))):
    highlights = [h.strip()[:160] for h in body.highlights if h.strip()]
    if body.published and not body.about.strip():
        raise HTTPException(422, "Write a few lines about the school before publishing the website")
    ctx.tenant.settings = {**(ctx.tenant.settings or {}), "website": {
        "published": body.published, "motto": body.motto.strip(), "about": body.about.strip(),
        "highlights": highlights}}
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.website", "tenant", ctx.tenant_id, published=body.published)
    ctx.db.commit()
    return _website(ctx.tenant)


class PostIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=2, max_length=8000)
    published: bool = True


@router.post("/posts")
def add_post(body: PostIn, ctx: Ctx = Depends(require(*ADMIN))):
    p = SitePost(tenant_id=ctx.tenant_id, title=body.title.strip(), body=body.body.strip(),
                 published=body.published, created_by=ctx.user.id)
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "site_post.create", "site_post", p.id)
    ctx.db.commit()
    return _post(p)


@router.put("/posts/{post_id}")
def edit_post(post_id: int, body: PostIn, ctx: Ctx = Depends(require(*ADMIN))):
    p = ctx.get(SitePost, post_id)
    p.title, p.body, p.published = body.title.strip(), body.body.strip(), body.published
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "site_post.update", "site_post", p.id)
    ctx.db.commit()
    return _post(p)


@router.delete("/posts/{post_id}")
def delete_post(post_id: int, ctx: Ctx = Depends(require(*ADMIN))):
    p = ctx.get(SitePost, post_id)
    ctx.db.delete(p)
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "site_post.delete", "site_post", post_id)
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------------------------- public

def _school(db: Session, slug: str) -> Tenant:
    t = db.scalar(select(Tenant).where(Tenant.slug == slug))
    if t is None or (t.settings or {}).get("suspended"):
        raise HTTPException(404, "No school with this address")
    return t


@public.get("/{slug}")
def school_site(slug: str, db: Session = Depends(get_db)):
    t = _school(db, slug)
    w = _website(t)
    if not w["published"]:
        raise HTTPException(404, "This school has not published its website yet")
    posts = db.scalars(select(SitePost).where(SitePost.tenant_id == t.id, SitePost.published.is_(True))
                       .order_by(SitePost.created_at.desc(), SitePost.id.desc()).limit(12)).all()
    return {"name": t.name, "slug": t.slug, "county": t.county, "kind": t.kind, "phone": t.phone,
            "email": t.email, "address": t.address, "motto": w["motto"], "about": w["about"],
            "highlights": w["highlights"], "brand_colour": (t.settings or {}).get("brand_colour"),
            "logo": logo_url(db, t), "admissions_open": admission_settings(t)["open"],
            "posts": [{"id": p.id, "title": p.title, "body": p.body, "created_at": p.created_at} for p in posts]}


@public.get("/{slug}/logo")
def school_logo(slug: str, db: Session = Depends(get_db)):
    t = _school(db, slug)
    logo = db.scalar(select(SchoolLogo).where(SchoolLogo.tenant_id == t.id))
    if logo is None:
        raise HTTPException(404, "This school has no logo")
    return Response(logo.data, media_type=logo.content_type, headers={
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'",
        "Cache-Control": "public, max-age=86400"})  # the address changes with each new logo
