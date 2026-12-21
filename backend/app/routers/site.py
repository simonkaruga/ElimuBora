"""The school's brand (logo and colour) and its free public website: about, highlights, contacts, news and a link
to apply online. The website is off until the head publishes it."""
import json
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ADMIN, Ctx, require
from ..models import SchoolCover, SchoolLogo, SitePost, Tenant
from ..services import antivirus
from ..services.files import PHOTO_TYPES
from ..util import audit, now
from .admissions import _settings as admission_settings

router = APIRouter(prefix="/api/site", tags=["school website"])
public = APIRouter(prefix="/api/public/schools", tags=["school website"])

LOGO_MAX = 300 * 1024
COVER_MAX = 900 * 1024
COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


def logo_url(db: Session, t: Tenant) -> str | None:
    at = db.scalar(select(SchoolLogo.updated_at).where(SchoolLogo.tenant_id == t.id))
    return f"/api/public/schools/{t.slug}/logo?v={int(at.timestamp())}" if at else None


def cover_url(db: Session, t: Tenant) -> str | None:
    at = db.scalar(select(SchoolCover.updated_at).where(SchoolCover.tenant_id == t.id))
    return f"/api/public/schools/{t.slug}/cover?v={int(at.timestamp())}" if at else None


def brand(db: Session, t: Tenant) -> dict:
    """For the signed-in portal: the school's colour, logo and cover photo, if it set them."""
    return {"slug": t.slug, "brand_colour": (t.settings or {}).get("brand_colour"), "logo": logo_url(db, t),
            "cover": cover_url(db, t)}


def _website(t: Tenant) -> dict:
    w = (t.settings or {}).get("website") or {}
    return {"published": bool(w.get("published")), "motto": w.get("motto") or "", "about": w.get("about") or "",
            "highlights": list(w.get("highlights") or [])}


def _post(p: SitePost) -> dict:
    return {"id": p.id, "title": p.title, "body": p.body, "published": p.published, "created_at": p.created_at}


def _read_image(up: UploadFile, what: str, most: int) -> tuple[str, bytes]:
    data = up.file.read(most + 1)
    if len(data) > most:
        raise HTTPException(413, f"The {what} is too large ({most // 1024} KB at most). The page shrinks it before "
                                 "sending.")
    for ctype, magic in PHOTO_TYPES.items():
        if data.startswith(magic) and (ctype != "image/webp" or data[8:12] == b"WEBP"):
            antivirus.check(f"The {what}", data)
            return ctype, data
    raise HTTPException(422, f"Use a PNG, JPG or WebP {what}")


def _read_logo(up: UploadFile) -> tuple[str, bytes]:
    return _read_image(up, "logo", LOGO_MAX)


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


@router.put("/cover")
def put_cover(file: UploadFile = File(...), ctx: Ctx = Depends(require(*ADMIN))):
    ctype, data = _read_image(file, "cover photo", COVER_MAX)
    cover = ctx.db.scalar(select(SchoolCover).where(SchoolCover.tenant_id == ctx.tenant_id).with_for_update())
    if cover is None:
        cover = SchoolCover(tenant_id=ctx.tenant_id)
        ctx.db.add(cover)
    cover.content_type, cover.size, cover.data, cover.uploaded_by, cover.updated_at = (
        ctype, len(data), data, ctx.user.id, now())
    audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.cover", "tenant", ctx.tenant_id, size=len(data))
    try:
        ctx.db.commit()
    except IntegrityError:
        ctx.db.rollback()
        raise HTTPException(409, "Someone else just changed the cover photo. Try again.")
    return brand(ctx.db, ctx.tenant)


@router.delete("/cover")
def delete_cover(ctx: Ctx = Depends(require(*ADMIN))):
    cover = ctx.db.scalar(select(SchoolCover).where(SchoolCover.tenant_id == ctx.tenant_id))
    if cover:
        ctx.db.delete(cover)
        audit(ctx.db, ctx.tenant_id, ctx.user.id, "school.cover_removed", "tenant", ctx.tenant_id)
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
            "logo": logo_url(db, t), "cover": cover_url(db, t), "admissions_open": admission_settings(t)["open"],
            "posts": [{"id": p.id, "title": p.title, "body": p.body, "created_at": p.created_at} for p in posts]}


@public.get("/{slug}/page")
def school_page(slug: str, db: Session = Depends(get_db)):
    """The school's published website as plain HTML, for search engines, AI assistants and link previews
    (WhatsApp, Facebook), which do not run the app. nginx sends only those readers here; the words are the same."""
    from html import escape

    from .marketing import _base
    data = school_site(slug, db)
    base = _base()
    url = f"{base}/s/{data['slug']}"
    e = lambda v: escape(str(v or ""), quote=True)  # noqa: E731
    place = f" in {data['county']} County" if data.get("county") else ", Kenya"
    about = " ".join((data["about"] or "").split())
    description = (about[:157] + "…") if len(about) > 158 else (about or f"{data['name']}, a school{place}.")
    picture = data.get("cover") or data.get("logo")
    ld = {"@context": "https://schema.org", "@type": "School", "name": data["name"], "url": url,
          "description": description, "address": {"@type": "PostalAddress", "addressRegion": data.get("county") or None,
                                                  "streetAddress": data.get("address") or None, "addressCountry": "KE"}}
    if data.get("phone"):
        ld["telephone"] = "+" + data["phone"]
    if data.get("email"):
        ld["email"] = data["email"]
    if picture:
        ld["image"] = base + picture
    ld_json = json.dumps(ld, ensure_ascii=False).replace("<", "\\u003c")
    paras = "".join(f"<p>{e(x.strip())}</p>" for x in (data["about"] or "").split("\n") if x.strip())
    highlights = "".join(f"<li>{e(h)}</li>" for h in data["highlights"])
    posts = "".join(f"<article><h3>{e(p['title'])}</h3><p>{e(p['body'])}</p></article>" for p in data["posts"])
    contact = "".join(f"<li>{label}: {e(v)}</li>" for label, v in (("Phone", "+" + data["phone"] if data.get("phone") else None),
                      ("Email", data.get("email")), ("Address", data.get("address")), ("County", data.get("county"))) if v)
    apply = f'<p><a href="{e(base)}/apply/{e(data["slug"])}">Apply online for a place</a></p>' if data["admissions_open"] else ""
    image = f'<meta property="og:image" content="{e(base + picture)}" />' if picture else ""
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{e(data['name'])}{e(place)}</title>
<meta name="description" content="{e(description)}" />
<link rel="canonical" href="{e(url)}" />
<meta property="og:type" content="website" /><meta property="og:title" content="{e(data['name'])}" />
<meta property="og:description" content="{e(description)}" /><meta property="og:url" content="{e(url)}" />{image}
<script type="application/ld+json">{ld_json}</script>
</head><body><main>
<h1>{e(data['name'])}</h1>{f"<p><em>{e(data['motto'])}</em></p>" if data['motto'] else ""}
<section><h2>About the school</h2>{paras}</section>
{f"<section><h2>Highlights</h2><ul>{highlights}</ul></section>" if highlights else ""}
{f"<section><h2>News</h2>{posts}</section>" if posts else ""}
<section><h2>Contact</h2><ul>{contact}</ul>{apply}</section>
</main><footer><p>Free school website by <a href="{e(base)}/">ElimuBora</a>, school management for Kenya.</p></footer></body></html>"""
    return Response(html, media_type="text/html; charset=utf-8", headers={"Cache-Control": "public, max-age=600"})


def _public_image(row) -> Response:
    return Response(row.data, media_type=row.content_type, headers={
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'",
        "Cache-Control": "public, max-age=86400"})  # the address changes with each new picture


@public.get("/{slug}/logo")
def school_logo(slug: str, db: Session = Depends(get_db)):
    t = _school(db, slug)
    logo = db.scalar(select(SchoolLogo).where(SchoolLogo.tenant_id == t.id))
    if logo is None:
        raise HTTPException(404, "This school has no logo")
    return _public_image(logo)


@public.get("/{slug}/cover")
def school_cover(slug: str, db: Session = Depends(get_db)):
    t = _school(db, slug)
    cover = db.scalar(select(SchoolCover).where(SchoolCover.tenant_id == t.id))
    if cover is None:
        raise HTTPException(404, "This school has no cover photo")
    return _public_image(cover)
