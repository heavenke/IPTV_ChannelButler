from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_session
from ..deps import clear_session_cookie, require_user, set_session_cookie
from ..models import User
from ..schemas import LoginRequest, PasswordChangeRequest, SetupRequest
from ..security import hash_password, read_session_token, verify_password


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/status")
async def auth_status(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict:
    user_count = int((await session.execute(select(func.count(User.id)))).scalar_one())
    user = None
    token = request.cookies.get(settings.cookie_name)
    if token:
        user_id = read_session_token(token)
        if user_id is not None:
            user = await session.get(User, user_id)
    return {
        "needs_setup": user_count == 0,
        "authenticated": user is not None,
        "username": user.username if user else None,
    }


@router.post("/setup")
async def setup_admin(
    payload: SetupRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> dict:
    user_count = int((await session.execute(select(func.count(User.id)))).scalar_one())
    if user_count > 0:
        raise HTTPException(status_code=409, detail="系统已经完成初始化")
    username = payload.username.strip()
    if len(username) < 3:
        raise HTTPException(status_code=422, detail="用户名至少 3 个字符")
    if len(payload.password) < 8:
        raise HTTPException(status_code=422, detail="密码至少 8 个字符")
    user = User(username=username, password_hash=hash_password(payload.password))
    session.add(user)
    await session.commit()
    await session.refresh(user)
    set_session_cookie(response, user)
    return {"ok": True, "authenticated": True, "username": user.username}


@router.post("/login")
async def login(
    payload: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> dict:
    user = (
        await session.execute(select(User).where(User.username == payload.username.strip()))
    ).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )
    set_session_cookie(response, user)
    return {"ok": True, "authenticated": True, "username": user.username}


@router.post("/logout")
async def logout(response: Response) -> dict:
    clear_session_cookie(response)
    return {"ok": True}


@router.post("/password")
async def change_password(
    payload: PasswordChangeRequest,
    response: Response,
    user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if len(payload.new_password) < 8:
        raise HTTPException(status_code=422, detail="新密码至少 8 个字符")
    user.password_hash = hash_password(payload.new_password)
    await session.commit()
    set_session_cookie(response, user)
    return {"ok": True}
