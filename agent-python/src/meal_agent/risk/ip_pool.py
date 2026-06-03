"""商用代理 IP 池（按 ADR 0006 §4 IP 池）。

设计:
- 池内存可用 IP 列表（Redis ZSET, score = 上次使用时间戳, LRU 选取）
- 同一账号 1 小时内最多用 3 个不同 IP（防风控"换 IP 太频繁"特征）
- IP 失败后写 ZSET 隔离（短 TTL），不再被分配
- 商用代理服务（芝麻 / 蘑菇 / 青果）按需拉取新 IP

为什么用 ZSET 而不是 LIST:
- LIST 只能 FIFO / LIFO 弹出，无"按时间选"语义
- ZSET 可以 ZADD score=now, ZRANGEBYSCORE 选"最久未用"

为什么"同账号 1 小时最多 3 IP":
- 美团风控对"短时间多 IP 登录同一账号"敏感（异地登录特征）
- 但完全锁死 IP 也不行（IP 被封后无法恢复）
- 3 IP / 小时是经验折中
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import redis.asyncio as aioredis
from loguru import logger

from meal_agent.config import settings

# Redis key 模板
_POOL_ZSET_KEY = "risk:ip_pool:available"        # ZSET: score=last_used_ts, member=ip:port
_POOL_FAILED_KEY = "risk:ip_pool:failed"          # ZSET: score=fail_ts, member=ip:port (TTL 5min)
_USER_IP_HISTORY_KEY = "risk:ip_pool:user_history:{user_id}"  # ZSET: score=ts, member=ip:port

# 策略常量（按 ADR 0006 §4）
FAILED_IP_TTL_SECONDS = 300          # 失败 IP 5 分钟内不再分配
USER_IP_WINDOW_SECONDS = 3600        # 同账号 IP 滑动窗口 1 小时
USER_IP_MAX_IN_WINDOW = 3            # 窗口内最多 3 个不同 IP


class IpPoolError(Exception):
    """IP 池操作失败。"""


@dataclass(slots=True)
class IpLease:
    """单次 IP 租约。

    Attributes:
        ip:       "1.2.3.4:8888" 格式（host:port，模拟器 HTTP 代理直接用）。
        leased_at: 租约起始时间戳（秒）。
    """

    ip: str
    leased_at: float


class IpPool:
    """代理 IP 池（LRU 选取 + 失败隔离 + 同账号频率限制）。"""

    def __init__(
        self,
        redis_url: str | None = None,
        api_key: str | None = None,
        endpoint: str | None = None,
    ) -> None:
        self._redis_url = redis_url or settings.redis_url
        self._api_key = api_key or settings.ip_pool_api_key
        self._endpoint = endpoint or settings.ip_pool_endpoint
        self._redis: aioredis.Redis | None = None

    async def _get_redis(self) -> aioredis.Redis:
        if self._redis is None:
            self._redis = aioredis.from_url(
                self._redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_timeout=3.0,
                socket_connect_timeout=3.0,
            )
        return self._redis

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    async def acquire(
        self,
        user_id: str,
        *,
        now: float | None = None,
    ) -> IpLease:
        """为 user 选一个 IP。

        选取策略:
        1. 清理失败列表中超 TTL 的 IP
        2. 清理 user IP 历史中超出 1h 窗口的 IP
        3. 优先选"用户过去 1h 已用过"的 IP（保持 IP 稳定）
        4. 否则按 LRU（最久未用）选一个新 IP
        5. 池空时按需拉取（mock 模式直接抛错）
        """
        ts = now if now is not None else time.time()
        r = await self._get_redis()

        # 1) 清理过期失败 IP
        await r.zremrangebyscore(_POOL_FAILED_KEY, "-inf", ts - FAILED_IP_TTL_SECONDS)

        # 2) 清理用户 IP 历史中超 1h 的项（只滑动窗口，不删 key）
        await r.zremrangebyscore(
            _USER_IP_HISTORY_KEY.format(user_id=user_id),
            "-inf",
            ts - USER_IP_WINDOW_SECONDS,
        )

        # 3) 已失败 IP 黑名单（ZRANGEBYSCORE 取全部失败的 IP，便于过滤）
        failed_ips = set(
            await r.zrangebyscore(_POOL_FAILED_KEY, ts - FAILED_IP_TTL_SECONDS, ts)
        )

        # 4) 优先选 user 历史中"在池内"的 IP（保稳定）
        user_history = await r.zrange(
            _USER_IP_HISTORY_KEY.format(user_id=user_id), 0, -1
        )
        for ip in user_history:
            if ip in failed_ips:
                continue
            await self._touch(r, ip, ts, user_id)
            logger.debug(
                "[ip_pool] user={} 复用历史 IP={} (stability)",
                user_id, ip,
            )
            return IpLease(ip=ip, leased_at=ts)

        # 5) 检查 user 窗口内 IP 数量是否已达上限
        history_size = await r.zcard(
            _USER_IP_HISTORY_KEY.format(user_id=user_id)
        )
        if history_size >= USER_IP_MAX_IN_WINDOW:
            # 复用窗口内最旧的那个（最久没用过）
            oldest = await r.zrange(
                _USER_IP_HISTORY_KEY.format(user_id=user_id), 0, 0
            )
            if oldest and oldest[0] not in failed_ips:
                ip = oldest[0]
                await self._touch(r, ip, ts, user_id)
                logger.warning(
                    "[ip_pool] user={} 已达窗口 IP 上限 {}，复用最旧 IP={}",
                    user_id, USER_IP_MAX_IN_WINDOW, ip,
                )
                return IpLease(ip=ip, leased_at=ts)
            # 唯一的最旧也失败了 → 等池刷新，不暴露
            raise IpPoolError(
                f"user={user_id} 窗口内所有 IP 均已失败，等待刷新"
            )

        # 6) 按 LRU 选池里的 IP
        candidates = await r.zrange(_POOL_ZSET_KEY, 0, -1)
        for ip in candidates:
            if ip in failed_ips:
                continue
            await self._touch(r, ip, ts, user_id)
            logger.debug(
                "[ip_pool] user={} LRU 选 IP={}",
                user_id, ip,
            )
            return IpLease(ip=ip, leased_at=ts)

        # 7) 池空 → 拉新 IP（mock 模式直接抛错）
        new_ip = await self._fetch_from_provider(r, ts)
        if new_ip is None:
            raise IpPoolError("IP 池为空且无法从上游拉取")
        await self._touch(r, new_ip, ts, user_id)
        return IpLease(ip=new_ip, leased_at=ts)

    async def mark_failed(self, ip: str, *, now: float | None = None) -> None:
        """把 IP 标为失败（5 分钟内不分配）。"""
        ts = now if now is not None else time.time()
        r = await self._get_redis()
        await r.zadd(_POOL_FAILED_KEY, {ip: ts})
        logger.warning("[ip_pool] IP 标失败 ip={}", ip)

    async def release(self, ip: str) -> None:
        """释放租约（不删 ZSET，下次还能选）。"""
        # LRU 语义下 release = 把 score 调到 now（"刚用完"）
        r = await self._get_redis()
        await r.zadd(_POOL_ZSET_KEY, {ip: time.time()})
        logger.debug("[ip_pool] IP 释放回池 ip={}", ip)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    async def _touch(
        self,
        r: aioredis.Redis,
        ip: str,
        ts: float,
        user_id: str,
    ) -> None:
        """更新 LRU 时间戳 + 写 user 历史。"""
        await r.zadd(_POOL_ZSET_KEY, {ip: ts})
        await r.zadd(_USER_IP_HISTORY_KEY.format(user_id=user_id), {ip: ts})
        # 顺手给 user 历史设个 TTL（2 倍窗口），避免无活动用户堆积
        await r.expire(
            _USER_IP_HISTORY_KEY.format(user_id=user_id),
            USER_IP_WINDOW_SECONDS * 2,
        )

    async def _fetch_from_provider(
        self,
        r: aioredis.Redis,
        ts: float,
    ) -> str | None:
        """从商用代理服务拉一个新 IP。

        真实环境会 httpx.get(ip_pool_endpoint + "?key=...&num=1")。
        当前未配 endpoint（开发环境 mock 模式）→ 返回 None。
        """
        if not self._endpoint or not self._api_key:
            return None
        # 真实实现占位（不在本阶段补 httpx 调用，避免引入未测试的网络依赖）
        return None


__all__ = [
    "FAILED_IP_TTL_SECONDS",
    "IpLease",
    "IpPool",
    "IpPoolError",
    "USER_IP_HISTORY_KEY",
    "USER_IP_MAX_IN_WINDOW",
    "USER_IP_WINDOW_SECONDS",
]
