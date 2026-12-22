from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..deps import require_user
from ..models import LiveSource, User
from ..services.live_preview import inspect_preview, preview_media

router = APIRouter(prefix="/api/live/preview", tags=["live"], dependencies=[Depends(require_user)])


async def _load_source(source_id: int, request: Request, session: AsyncSession) -> str:
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise HTTPException(403, "请在频道管家页面内播放预览")
    source = await session.get(LiveSource, source_id)
    if source is None or not source.enabled:
        raise HTTPException(404, "未找到已启用的直播线路")
    url = source.url
    await session.close()
    return url


@router.get("/{source_id}/info")
async def preview_info(
    source_id: int, request: Request, response: Response, session: AsyncSession = Depends(get_session),
) -> dict:
    url = await _load_source(source_id, request, session)
    mode = await inspect_preview(url)
    response.headers["Cache-Control"] = "private, no-store"
    filename = "index.m3u8" if mode == "hls" else "media"
    return {"format": mode, "url": f"/api/live/preview/{source_id}/{filename}"}


@router.get("/{source_id}/media")
@router.get("/{source_id}/index.m3u8")
async def preview_entry(
    source_id: int, request: Request, user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    user_id = user.id
    url = await _load_source(source_id, request, session)
    return await preview_media(url, user_id, source_id, None, request.headers.get("range"))


@router.get("/{source_id}/asset/{token}")
async def preview_asset(
    source_id: int, token: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{24}$")],
    request: Request, user: User = Depends(require_user), session: AsyncSession = Depends(get_session),
) -> Response:
    user_id = user.id
    url = await _load_source(source_id, request, session)
    return await preview_media(url, user_id, source_id, token, request.headers.get("range"))
