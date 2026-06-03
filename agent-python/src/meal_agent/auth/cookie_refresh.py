"""Cookie 过期检测 + 自动续登(按 ADR 0005 §2,阶段 3 接口先行)。

设计:
- CookieRefresher 持有 Vault + Redis + LoginService 三个依赖,由 routes / state_machine 注入
- 提供:
  - load(user_id) -> MeituanCookie | None:从 Redis 读 + 解密 + 过期判断
  - save(cookie):加密 + 写 Redis
  - refresh_if_needed(user_id):read -> 如已过期 / 找不到 -> 调 LoginService.scan_login(mock=True) -> save
  - is_valid(user_id):快查接口,供 state_machine 启动前预检

阶段 3 vs 阶段 4 边界:
- 阶段 3:refresh 走 mock 登录(默认),小程序前端联调
- 阶段 4:把 mock=False 打开,接真机扫码
"""

from __future__ import annotations

import time

import redis.asyncio as aioredis
from loguru import logger

from meal_agent.auth.cookie_vault import (
    CookieBlob,
    CookieVault,
    CookieVaultDecryptError,
    MeituanCookie,
)
from meal_agent.auth.meituan_login import (
    LoginResult,
    LoginStatus,
    MeituanLoginService,
)
from meal_agent.config import settings


class CookieNotFoundError(Exception):
    """Redis 中找不到该 user_id 的 cookie blob。"""


class CookieRefreshError(Exception):
    """续登失败(扫码超时/取消/抓 cookie 失败)。"""


class CookieRefresher:
    """Cookie 生命周期管理器。

    职责边界:
    - 只管 Redis 持久化 + 过期检测 + 触发续登
    - 不管"什么时候要登"(由 state_machine 启动前调 is_valid)
    - 不管"登录 UI 流程"(委托给 MeituanLoginService)
    """

    def __init__(
        self,
        vault: CookieVault,
        login_service: MeituanLoginService,
        redis_url: str | None = None,
    ) -> None:
        self._vault = vault
        self._login = login_service
        self._redis_url = redis_url or settings.redis_url
        self._prefix = settings.cookie_redis_prefix
        self._redis: aioredis.Redis | None = None

    async def _get_redis(self) -> aioredis.Redis:
        """懒加载 Redis 连接(单例,FastAPI lifespan 末尾 close)。"""
        if self._redis is None:
            # decode_responses=False:cookie blob 是 raw bytes,不能按 utf-8 解码
            self._redis = aioredis.from_url(
                self._redis_url,
                decode_responses=False,
                socket_timeout=3.0,
                socket_connect_timeout=3.0,
            )
        return self._redis

    def _key(self, user_id: str) -> str:
        """Redis key:meituan:cookie:<user_id> — 严格按 user_id 隔离(红线 #3)。"""
        return f"{self._prefix}{user_id}"

    # ------------------------------------------------------------------
    # 读写
    # ------------------------------------------------------------------

    async def load(self, user_id: str) -> MeituanCookie:
        """从 Redis 读出加密 blob -> 解密 -> 返回 MeituanCookie。

        Raises:
            CookieNotFoundError: Redis 里没这个 user 的 cookie(从未登录)。
            CookieVaultDecryptError: AAD 不匹配 / 密钥错(密文被人为污染)。
        """
        r = await self._get_redis()
        raw = await r.get(self._key(user_id))
        if raw is None:
            raise CookieNotFoundError(f"user_id={user_id} 无 cookie blob,需先扫码登录")
        blob = CookieBlob.from_bytes(raw)
        return self._vault.decrypt(blob, user_id=user_id)

    async def save(self, cookie: MeituanCookie, *, ttl_seconds: int | None = None) -> None:
        """加密 + 写 Redis,可选 TTL(默认与 expires_at 对齐)。

        TTL 策略:
        - 显式 ttl_seconds 优先
        - 否则按 cookie.expires_at 算
        - 都没有 -> 用 settings.meituan_cookie_ttl_seconds(7 天)兜底
        """
        if not cookie.user_id:
            raise CookieRefreshError("cookie.user_id 缺失,无法 save")

        blob = self._vault.encrypt(cookie)
        raw = blob.to_bytes()

        if ttl_seconds is None:
            if cookie.expires_at is not None:
                ttl_seconds = max(60, int(cookie.expires_at - time.time()))
            else:
                ttl_seconds = settings.meituan_cookie_ttl_seconds

        r = await self._get_redis()
        await r.set(self._key(cookie.user_id), raw, ex=ttl_seconds)

        logger.info(
            "[cookie_refresh] saved user_id={} blob_bytes={} ttl={}s",
            cookie.user_id, len(raw), ttl_seconds,
        )

    async def delete(self, user_id: str) -> None:
        """删除某 user 的 cookie(用户主动登出 / 强制吊销时调)。"""
        r = await self._get_redis()
        await r.delete(self._key(user_id))
        logger.info("[cookie_refresh] deleted user_id={}", user_id)

    # ------------------------------------------------------------------
    # 续登 / 状态查询
    # ------------------------------------------------------------------

    async def is_valid(self, user_id: str) -> bool:
        """快查:Redis 有 + 未过期 + 能解密。state_machine 启动前必调。

        失败不抛错,只返回 False — 调用方按需触发 refresh_if_needed。
        """
        try:
            cookie = await self.load(user_id)
        except (CookieNotFoundError, CookieVaultDecryptError) as e:
            logger.debug("[cookie_refresh] is_valid user_id={} -> False ({})", user_id, e)
            return False
        return not cookie.is_expired()

    async def refresh_if_needed(
        self,
        user_id: str,
        *,
        mock: bool = True,
    ) -> MeituanCookie:
        """主入口:有效则直接返回,否则触发扫码续登。

        Args:
            user_id: 要刷新的用户 ID。
            mock:    阶段 3 默认走 mock 流程(扫码 UI 阶段 4 接真)。

        Returns:
            刷新后的 MeituanCookie。

        Raises:
            CookieRefreshError: 扫码超时/取消/失败。
        """
        try:
            cookie = await self.load(user_id)
            if not cookie.is_expired():
                logger.debug("[cookie_refresh] cookie 仍有效 user_id={}", user_id)
                return cookie
            logger.info("[cookie_refresh] cookie 已过期 user_id={},触发续登", user_id)
        except CookieNotFoundError:
            logger.info("[cookie_refresh] cookie 未找到 user_id={},触发首次登录", user_id)
        except CookieVaultDecryptError:
            # 密文损坏 -> 删掉重新登
            logger.warning("[cookie_refresh] cookie 解密失败 user_id={},清理后重登", user_id)
            await self.delete(user_id)

        # 触发登录
        result: LoginResult = await self._login.scan_login(user_id, mock=mock)
        if result.status != LoginStatus.SUCCESS or result.cookie is None:
            raise CookieRefreshError(
                f"扫码续登失败 user_id={user_id} status={result.status.value} "
                f"reason={result.reason}"
            )
        await self.save(result.cookie)
        return result.cookie

    async def close(self) -> None:
        """关闭 Redis 连接(FastAPI lifespan 末尾调用)。"""
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


__all__ = [
    "CookieNotFoundError",
    "CookieRefreshError",
    "CookieRefresher",
]
