"""FastAPI 路由 — /api/v1/auth/meituan/*.

只暴露 4 个端点:
- POST   /refresh        触发扫码续登(异步,返回 task_id 让前端轮询)
- GET    /status         查询 cookie 状态(是否存在 + 是否过期)
- POST   /scan/{user_id} mock 扫码完成(阶段 3 联调用)
- DELETE /cookie         主动注销(吊销该 user 的 cookie)
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status
from pydantic import BaseModel, Field

from meal_agent.auth.cookie_refresh import (
    CookieNotFoundError,
    CookieRefresher,
    CookieRefreshError,
)
from meal_agent.auth.cookie_vault import CookieVault, CookieVaultError
from meal_agent.auth.meituan_login import LoginStatus, MeituanLoginService

router = APIRouter(prefix="/api/v1/auth/meituan", tags=["auth"])


# ---------------------------------------------------------------------------
# 模块单例 — 路由复用同一份 vault + login + refresher
# 测试时可调 reset_singletons() 清掉
# ---------------------------------------------------------------------------


_vault: CookieVault | None = None
_login: MeituanLoginService | None = None
_refresher: CookieRefresher | None = None


def _get_vault() -> CookieVault:
    global _vault
    if _vault is None:
        try:
            _vault = CookieVault()
        except CookieVaultError as e:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                f"CookieVault 初始化失败: {e}",
            ) from e
    return _vault


def _get_login() -> MeituanLoginService:
    global _login
    if _login is None:
        # 阶段 3 不接 DeviceSession(走 mock);阶段 4 注入真 session
        _login = MeituanLoginService(device=None)
    return _login


def _get_refresher() -> CookieRefresher:
    global _refresher
    if _refresher is None:
        _refresher = CookieRefresher(vault=_get_vault(), login_service=_get_login())
    return _refresher


def reset_singletons() -> None:
    """测试用 — 清单例。"""
    global _vault, _login, _refresher
    _vault = None
    _login = None
    _refresher = None


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------


class RefreshRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    mock: bool = Field(default=True, description="阶段 3 默认 mock,阶段 4 设 False")


class RefreshResponse(BaseModel):
    user_id: str
    status: str
    captured_at: float
    expires_at: float | None
    reason: str = ""


class CookieStatusResponse(BaseModel):
    user_id: str
    exists: bool
    is_valid: bool
    expires_at: float | None = None


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.post("/refresh", response_model=RefreshResponse)
async def refresh_cookie(req: RefreshRequest) -> RefreshResponse:
    """触发扫码续登(阶段 3 走 mock)。

    阶段 4 真机流程:本接口会立即返回 PENDING_SCAN + qr_image_b64,
    前端展示二维码,同时 Agent 后台轮询 dump_hierarchy 判断是否扫完;
    扫完后另一条 push 给前端。
    """
    refresher = _get_refresher()
    try:
        cookie = await refresher.refresh_if_needed(req.user_id, mock=req.mock)
    except CookieRefreshError as e:
        # 登录失败也回 200 — 前端按 status 判
        return RefreshResponse(
            user_id=req.user_id,
            status=LoginStatus.FAILED.value,
            captured_at=0.0,
            expires_at=None,
            reason=str(e),
        )
    return RefreshResponse(
        user_id=cookie.user_id,
        status=LoginStatus.SUCCESS.value,
        captured_at=cookie.captured_at,
        expires_at=cookie.expires_at,
        reason="ok",
    )


@router.get("/status", response_model=CookieStatusResponse)
async def cookie_status(
    user_id: Annotated[str, Query(min_length=1)],
) -> CookieStatusResponse:
    """查询 cookie 状态。state_machine 启动前调一次。"""
    refresher = _get_refresher()
    try:
        cookie = await refresher.load(user_id)
    except CookieNotFoundError:
        return CookieStatusResponse(user_id=user_id, exists=False, is_valid=False)
    except Exception:  # noqa: BLE001 - 解密失败也算无效
        return CookieStatusResponse(user_id=user_id, exists=True, is_valid=False)
    return CookieStatusResponse(
        user_id=user_id,
        exists=True,
        is_valid=not cookie.is_expired(),
        expires_at=cookie.expires_at,
    )


@router.delete("/cookie/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_cookie(user_id: Annotated[str, Path(min_length=1)]) -> None:
    """用户主动登出 / 管理员吊销 — 删 Redis 中的 cookie blob。"""
    refresher = _get_refresher()
    await refresher.delete(user_id)


__all__ = ["reset_singletons", "router"]
