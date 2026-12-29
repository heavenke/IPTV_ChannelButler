from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import models  # noqa: F401 - registers SQLAlchemy models
from . import database
from .config import APP_VERSION, settings
from .database import Base, SessionLocal
from .routers import (
    auth,
    catalog,
    channel_library,
    epg,
    iptv,
    live,
    live_preview,
    logos,
    settings as settings_router,
    sources,
    system,
    tasks,
)
from .services.scheduler import Scheduler
from .services.channel_library import bind_catalogue, migrate_epg_group_memberships, refresh_live_channels, sync_channel_groups
from .services.seed import setup_defaults, setup_initial_admin
from .services.logo_service import ensure_preset_logos
from .services.site_maintenance import MaintenanceMiddleware
from .services.tasks import task_manager


WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"


async def wait_for_database() -> None:
    last_error: Exception | None = None
    for _ in range(30):
        try:
            async with database.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            return
        except Exception as exc:  # noqa: BLE001 - startup retry
            last_error = exc
            await asyncio.sleep(2)
    raise RuntimeError(f"数据库不可用：{last_error}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await wait_for_database()
    async with database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with SessionLocal() as session:
        await setup_defaults(session)
        await setup_initial_admin(session)
        if settings.enable_preset_logos:
            await ensure_preset_logos(session)
        await bind_catalogue(session)
        await sync_channel_groups(session)
        await migrate_epg_group_memberships(session)
        await refresh_live_channels(session)
        await session.commit()
    await task_manager.reset_stale_tasks()
    await task_manager.start()
    scheduler = Scheduler(task_manager)
    app.state.scheduler = scheduler
    await scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()
        await task_manager.stop()
        await database.engine.dispose()


app = FastAPI(
    title=f"{settings.app_title} ({settings.app_name})",
    description="IPTV 直播源、EPG 节目单与频道台标管理分发平台",
    version=APP_VERSION,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
app.add_middleware(MaintenanceMiddleware)

app.include_router(auth.router)
app.include_router(sources.router)
app.include_router(tasks.router)
app.include_router(catalog.router)
app.include_router(channel_library.router)
app.include_router(settings_router.router)
app.include_router(system.router)
app.include_router(epg.router)
app.include_router(iptv.router)
app.include_router(live.router)
app.include_router(live.public_router)
app.include_router(live_preview.router)
app.include_router(logos.router)
app.include_router(logos.public_router)


@app.get("/api/health")
async def health() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "app": settings.app_name,
        "name": settings.app_title,
        "version": APP_VERSION,
    }


if (WEB_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="接口不存在")
    if full_path:
        target = (WEB_DIR / full_path).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="资源不存在")
        if target.is_file():
            return FileResponse(target)
    index = WEB_DIR / "index.html"
    if index.is_file():
        return FileResponse(index, media_type="text/html")
    return JSONResponse(
        {
            "name": f"{settings.app_title} ({settings.app_name})",
            "message": "前端尚未构建。请执行 web 目录的 npm run build，或使用 Docker Compose 启动。",
        }
    )
