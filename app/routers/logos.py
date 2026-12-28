from __future__ import annotations

from typing import Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..channel_names import channel_identity
from ..database import get_session
from ..deps import require_user
from ..models import Channel, Logo, Setting
from ..schemas import LogoPatch
from ..serializers import iso
from ..services.logo_service import (
    create_custom_logo,
    delete_logo,
    find_logo_by_name,
    logo_file_path,
    rename_logo,
    replace_logo_image,
    sync_preset_logos,
)


router = APIRouter(
    prefix="/api/logos",
    tags=["logos"],
    dependencies=[Depends(require_user)],
)
public_router = APIRouter(tags=["logo-public"])


def _logo_dict(logo: Logo) -> dict:
    return {
        "id": logo.id,
        "name": logo.name,
        "filename": logo.filename,
        "is_preset": logo.is_preset,
        "mime": logo.mime,
        "size_bytes": logo.size_bytes,
        "image_url": f"/api/logo/id/{logo.id}?v={int(logo.updated_at.timestamp() * 1000000)}",
        "direct_url": f"/logo/{quote(logo.name, safe='')}.png",
        "created_at": iso(logo.created_at),
        "updated_at": iso(logo.updated_at),
    }


@router.get("")
async def list_logos(
    q: str | None = None,
    kind: Literal["all", "preset", "custom"] = "all",
    limit: int = Query(default=120, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> dict:
    conditions = []
    if kind == "preset":
        conditions.append(Logo.is_preset.is_(True))
    elif kind == "custom":
        conditions.append(Logo.is_preset.is_(False))
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conditions.append(or_(Logo.name.ilike(pattern), Logo.filename.ilike(pattern)))

    total = int(
        (await session.execute(select(func.count(Logo.id)).where(*conditions))).scalar_one()
    )
    preset_total = int(
        (
            await session.execute(
                select(func.count(Logo.id)).where(Logo.is_preset.is_(True))
            )
        ).scalar_one()
    )
    custom_total = int(
        (
            await session.execute(
                select(func.count(Logo.id)).where(Logo.is_preset.is_(False))
            )
        ).scalar_one()
    )
    logos = (
        await session.execute(
            select(Logo)
            .where(*conditions)
            .order_by(Logo.is_preset.asc(), Logo.name.asc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return {
        "total": total,
        "preset_total": preset_total,
        "custom_total": custom_total,
        "items": [_logo_dict(logo) for logo in logos],
    }


@router.post("/sync-presets")
async def sync_presets(session: AsyncSession = Depends(get_session)) -> dict:
    result = await sync_preset_logos(session)
    if result.get("directory"):
        row = await session.get(Setting, "logo_presets_imported")
        if row is None:
            session.add(Setting(key="logo_presets_imported", value=True))
        else:
            row.value = True
        await session.commit()
    return {"ok": True, **result}


@router.post("")
async def create_logo(
    name: str = Form(...),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        logo = await create_custom_logo(session, name, file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": _logo_dict(logo)}


@router.patch("/{logo_id}")
async def patch_logo(
    logo_id: int,
    payload: LogoPatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    logo = await session.get(Logo, logo_id)
    if logo is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    try:
        logo = await rename_logo(session, logo, payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": _logo_dict(logo)}


@router.post("/{logo_id}/replace")
async def replace_logo(
    logo_id: int, name: str = Form(...), file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> dict:
    logo = await session.get(Logo, logo_id, with_for_update=True)
    if logo is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    try:
        updated = await replace_logo_image(session, logo, name, file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": _logo_dict(updated)}


@router.delete("/{logo_id}")
async def remove_logo(
    logo_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    logo = await session.get(Logo, logo_id)
    if logo is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    await delete_logo(session, logo)
    return {"ok": True}


def _cache_headers(max_age: int = 86400) -> dict[str, str]:
    return {
        "Cache-Control": f"public, max-age={max_age}",
        "Access-Control-Allow-Origin": "*",
        "X-Content-Type-Options": "nosniff",
    }


def _image_response(logo: Logo) -> FileResponse:
    path = logo_file_path(logo)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="台标文件不存在")
    return FileResponse(
        path,
        media_type=logo.mime,
        headers=_cache_headers(),
    )


def _mapping_payload(request: Request, logos: list[Logo]) -> dict:
    base = str(request.base_url).rstrip("/")
    items = [
        {
            "name": logo.name,
            "url": f"{base}/logo/{quote(logo.name, safe='')}.png",
            "direct_url": f"{base}/logo/{quote(logo.name, safe='')}.png",
            "api_url": f"{base}/api/logo/id/{logo.id}",
        }
        for logo in logos
    ]
    return {
        "version": 1,
        "count": len(items),
        "base_url": f"{base}/logo",
        "logo_template": f"{base}/logo/{{name}}.png",
        "epg_data_url": f"{base}/logo/epg_data.json",
        "m3u_url": f"{base}/api/live/m3u",
        "logos": items,
        "map": {item["name"]: item["url"] for item in items},
    }


async def _all_logos(session: AsyncSession) -> list[Logo]:
    return (
        await session.execute(select(Logo).order_by(Logo.is_preset.desc(), Logo.name.asc()))
    ).scalars().all()


async def _alias_map(session: AsyncSession) -> dict[str, list[str]]:
    names = (await session.execute(select(Channel.name))).scalars().all()
    result: dict[str, list[str]] = {}
    for name in names:
        key = channel_identity(name).key
        if not key or key == "g:":
            continue
        bucket = result.setdefault(key, [])
        if name not in bucket:
            bucket.append(name)
    return result


@public_router.get("/api/logo/mapping.json")
@public_router.get("/api/logo/mapping")
@public_router.get("/logo/mapping.json")
async def logo_mapping(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    logos = await _all_logos(session)
    return JSONResponse(
        _mapping_payload(request, logos),
        headers=_cache_headers(60),
    )


@public_router.get("/api/logo/map.json")
@public_router.get("/logo/map.json")
async def logo_simple_map(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    logos = await _all_logos(session)
    base = str(request.base_url).rstrip("/")
    return JSONResponse(
        {
            logo.name: f"{base}/logo/{quote(logo.name, safe='')}.png"
            for logo in logos
        },
        headers=_cache_headers(60),
    )


@public_router.get("/api/logo/epg_data.json")
@public_router.get("/logo/epg_data.json")
async def logo_ku9_mapping(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> JSONResponse:
    logos = await _all_logos(session)
    aliases = await _alias_map(session)
    base = str(request.base_url).rstrip("/")
    epgs = []
    for logo in logos:
        names = [logo.name]
        for alias in aliases.get(logo.lookup_key, []):
            if alias not in names:
                names.append(alias)
        epgs.append(
            {
                "epgid": logo.name,
                "logo": f"{base}/logo/{quote(logo.name, safe='')}.png",
                "name": ",".join(name.replace(",", " ") for name in names[:16]),
            }
        )
    return JSONResponse(
        {"epgs": epgs},
        headers=_cache_headers(60),
    )


@public_router.get("/api/logo/id/{logo_id}")
@public_router.head("/api/logo/id/{logo_id}")
async def public_logo_by_id(
    logo_id: int,
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    logo = await session.get(Logo, logo_id)
    if logo is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    return _image_response(logo)


@public_router.get("/logo/id/{logo_id}")
@public_router.head("/logo/id/{logo_id}")
async def public_logo_by_id_alias(
    logo_id: int,
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    return await public_logo_by_id(logo_id, session)


@public_router.get("/api/logo/{name:path}")
@public_router.head("/api/logo/{name:path}")
@public_router.get("/logo/{name:path}")
@public_router.head("/logo/{name:path}")
async def public_logo_by_name(
    name: str,
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    logo = await find_logo_by_name(session, name)
    if logo is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    return _image_response(logo)


@public_router.get("/api/logo")
@public_router.head("/api/logo")
@public_router.get("/logo")
@public_router.head("/logo")
async def public_logo_query(
    name: str | None = None,
    ch: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    target = (ch or name or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="缺少频道名参数")
    logo = await find_logo_by_name(session, target)
    if logo is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    return _image_response(logo)
