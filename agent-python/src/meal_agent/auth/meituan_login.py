"""美团扫码登录 + Cookie 抓取(按 ADR 0005 §2,阶段 3 接口先行)。

阶段 3 范围:
- 提供接口 + mock 实现:扫码超时/扫码成功/取消 三个分支
- Cookie 抓取从 uiautomator2.dump_hierarchy + WebView 获取(阶段 4 接真)
- 抓到 Cookie 后由调用方 (routes.py) 加密写 Redis

阶段 4 真实实现需要做的事:
- 启动美团 App 到登录页(launcher activity = com.meituan.android.singleton.app.SingletonAppActivity)
- 切换到"扫码登录"tab
- 弹出二维码 -> Agent 截屏 -> 调 Java 推送给小程序展示 -> 用户用微信扫
- 轮询 dump_hierarchy 判断"是否已登录"(出现"我的"/"未登录"消失)
- 抓 Cookie:走 WebView debug API 或 hook 网络层(本仓库不接此层,留口子)
- 抓 device_id:dumpsys / settings get secure android_id

红线对齐:
- #5 不持久化美团密码:本服务从不接收密码,只处理 Cookie
- #3 多租户隔离:每次调用必带 user_id,Cookie 加密时 AAD 绑定该 user
"""

from __future__ import annotations

import asyncio
import enum
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from loguru import logger

from meal_agent.auth.cookie_vault import MeituanCookie
from meal_agent.config import settings

if TYPE_CHECKING:
    from meal_agent.device.session import DeviceSession


class LoginStatus(enum.StrEnum):
    """登录状态机 — 与 Java 端 LoginStatusEnum 对齐。"""

    PENDING_SCAN = "pending_scan"      # 二维码已弹,等待用户扫
    SUCCESS = "success"                # 用户已扫且授权,Cookie 已抓
    TIMEOUT = "timeout"                # 60s 内未扫
    USER_CANCELLED = "user_cancelled"  # 用户在小程序里取消
    FAILED = "failed"                  # 抓 Cookie 失败 / 设备异常


@dataclass(slots=True)
class LoginResult:
    """登录流程的最终结果。

    cookie 仅在 status=SUCCESS 时非 None;其余情况 reason 给出失败原因。
    """

    user_id: str
    status: LoginStatus
    cookie: MeituanCookie | None = None
    qr_image_b64: str = ""        # 给前端展示的二维码截图(base64 JPEG)
    reason: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float = 0.0


class MeituanLoginService:
    """美团扫码登录服务 — 阶段 3 提供接口与 mock 实现。

    用法:
        svc = MeituanLoginService(device=session)
        result = await svc.scan_login(user_id="u_123", mock=True)
        if result.status == LoginStatus.SUCCESS:
            blob = vault.encrypt(result.cookie)
            ...
    """

    def __init__(self, device: DeviceSession | None = None) -> None:
        # device 可为 None(纯 mock 流程或后续注入);真实流程必须传
        self._device = device
        self._qr_timeout_s = settings.meituan_login_qr_timeout_seconds
        self._cookie_ttl_s = settings.meituan_cookie_ttl_seconds

    async def scan_login(
        self,
        user_id: str,
        *,
        mock: bool = False,
        mock_status: LoginStatus = LoginStatus.SUCCESS,
    ) -> LoginResult:
        """触发美团扫码登录流程。

        Args:
            user_id: 谁的账号,加密时作为 AAD,运行时只此一处入参。
            mock:    True 时走 mock 分支(阶段 3 默认开),阶段 4 设 False 走真机。
            mock_status: mock 模式下要返回的最终状态(用于测试不同分支)。

        Returns:
            LoginResult — status / cookie / reason / 时间戳。
        """
        started_at = time.time()
        logger.info(
            "[meituan_login] start user_id={} mock={} qr_timeout={}s",
            user_id, mock, self._qr_timeout_s,
        )

        if mock:
            return await self._mock_flow(user_id, mock_status, started_at)
        return await self._real_flow(user_id, started_at)

    # ---------------------------------------------------------------------
    # mock 分支 — 阶段 3 默认走这里,小程序前端联调用
    # ---------------------------------------------------------------------

    async def _mock_flow(
        self,
        user_id: str,
        target: LoginStatus,
        started_at: float,
    ) -> LoginResult:
        """mock:模拟扫码等待 1s,按 target 返回。"""
        await asyncio.sleep(1.0)

        if target == LoginStatus.SUCCESS:
            mock_cookie = MeituanCookie(
                user_id=user_id,
                cookies={
                    "token": f"mock-token-{user_id}-{int(started_at)}",
                    "uuid": f"mock-uuid-{user_id}",
                },
                device_id=f"mock-device-{user_id}",
                captured_at=time.time(),
                expires_at=time.time() + self._cookie_ttl_s,
            )
            return LoginResult(
                user_id=user_id,
                status=LoginStatus.SUCCESS,
                cookie=mock_cookie,
                qr_image_b64="",  # 阶段 4 接真时填
                reason="mock_success",
                started_at=started_at,
                finished_at=time.time(),
            )

        return LoginResult(
            user_id=user_id,
            status=target,
            cookie=None,
            reason=f"mock_{target.value}",
            started_at=started_at,
            finished_at=time.time(),
        )

    # ---------------------------------------------------------------------
    # real 分支 — 阶段 4 接入,这里只留接口骨架 + NotImplementedError
    # ---------------------------------------------------------------------

    async def _real_flow(self, user_id: str, started_at: float) -> LoginResult:
        """真机扫码 — 阶段 4 实现。当前显式抛错,避免被误用。

        实现要点(留给阶段 4):
        1. self._device.connect() + app_start("com.sankuai.meituan")
        2. xpath 找"扫码登录" tab 并 click
        3. 截屏弹窗中的二维码区域 -> 转 base64 -> 设到 LoginResult.qr_image_b64
        4. 同时调 Java HTTP 把 qr 推给小程序(由 routes.py 顶层 orchestrator 做)
        5. 轮询 dump_hierarchy 找"我的"按钮(已登录标志),超时返回 TIMEOUT
        6. 抓 Cookie:webview_devtools_protocol / hook,封装成 MeituanCookie
        """
        if self._device is None:
            return LoginResult(
                user_id=user_id,
                status=LoginStatus.FAILED,
                reason="real_flow_requires_device_session",
                started_at=started_at,
                finished_at=time.time(),
            )

        # 阶段 4 接入点 — 阶段 3 显式抛错避免误调
        raise NotImplementedError(
            "Real Meituan QR login flow is reserved for stage 4. "
            "Use mock=True in stage 3."
        )


__all__ = [
    "LoginResult",
    "LoginStatus",
    "MeituanLoginService",
]
