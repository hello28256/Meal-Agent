"""用户接管通知（按 ADR 0004 §6 接管流程）。

流程:
1. Agent 调用 ``HandoffRequester.request(user_id, reason, screenshot_b64)``
2. handoff 通过 HTTP POST 调 Java ``/api/v1/notify/handoff``（Java 推微信订阅消息）
3. Java 返回 task_id
4. handoff 写 Redis 冷却 key: ``handoff:cooldown:<user_id>`` 30 分钟
5. Agent 暂停该 user_id 的所有任务（由调用方负责,本模块不持有任务状态）

红线对齐:
- #1 Agent 永远不代付:handoff 触发后由用户在小程序内接管付款
- #3 多租户隔离:cooldown key 严格按 user_id 隔离
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx
import redis.asyncio as aioredis
from loguru import logger

from meal_agent.config import settings
from meal_agent.notify.log import log_event

# Redis 冷却 key 模板 —— 30 分钟,按 user_id 隔离
COOLDOWN_KEY_TEMPLATE = "handoff:cooldown:{user_id}"


@dataclass(slots=True)
class HandoffResponse:
    """Java 返回值 + 本地计算的冷却到期时间。

    Attributes:
        task_id:    Java 给本次接管分配的工单 ID(用于后端审计/排重)。
        user_id:    触发接管的用户 ID(多租户隔离的最小粒度)。
        cooldown_until: 冷却结束时间戳(秒);调用方应暂停该用户所有任务到这一刻。
        requested_at:   请求发起的本地时间戳(秒),便于和 Java 日志对账。
    """

    task_id: str
    user_id: str
    cooldown_until: float
    requested_at: float


class HandoffRequester:
    """用户接管请求器（异步）。

    职责:
    - POST 调 Java ``/api/v1/notify/handoff``
    - 写 Redis 冷却 key(按 user_id 隔离)
    - 通过 ``log_event`` 写结构化审计日志

    不持有任何"任务状态" —— 状态由 Java / 状态机管,这里只发通知 + 设冷却。
    """

    def __init__(
        self,
        java_base_url: str | None = None,
        endpoint: str | None = None,
        cooldown_seconds: int | None = None,
        redis_url: str | None = None,
        timeout: float = 5.0,
    ) -> None:
        self._java_base_url = (java_base_url or settings.backend_java_base_url).rstrip("/")
        self._endpoint = endpoint or settings.handoff_java_endpoint
        self._cooldown_seconds = (
            cooldown_seconds if cooldown_seconds is not None else settings.handoff_cooldown_seconds
        )
        self._redis_url = redis_url or settings.redis_url
        self._timeout = timeout
        self._redis: aioredis.Redis | None = None

    async def _get_redis(self) -> aioredis.Redis:
        """懒加载 Redis 连接(单例,便于在 FastAPI lifespan 中 close)。"""
        if self._redis is None:
            self._redis = aioredis.from_url(
                self._redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_timeout=3.0,
                socket_connect_timeout=3.0,
            )
        return self._redis

    async def request(
        self,
        user_id: str,
        reason: str,
        screenshot_b64: str | None = None,
        task_id: str | None = None,
    ) -> HandoffResponse:
        """触发用户接管。

        Args:
            user_id: 触发接管的用户 ID(多租户隔离的最小粒度)。
            reason: 接管原因(验证码/登录失效/风控弹窗/...),
                    与 ``AnomalyReport.category`` 保持一致。
            screenshot_b64: 现场截图 base64(供 Java 转存 + 推送给用户)。
            task_id: 关联的任务 ID(若有)。

        Returns:
            ``HandoffResponse``,含 Java 返回的 task_id 与冷却到期时间。

        Raises:
            httpx.HTTPError: Java 调用失败(4xx/5xx/超时)。
            redis.RedisError: Redis 写冷却失败。
        """
        url = f"{self._java_base_url}{self._endpoint}"
        payload = {
            "user_id": user_id,
            "reason": reason,
            "screenshot_b64": screenshot_b64 or "",
            "task_id": task_id or "",
            "cooldown_seconds": self._cooldown_seconds,
        }

        requested_at = time.time()

        # 1) 调 Java
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        java_task_id = str(data["task_id"])
        cooldown_until = requested_at + self._cooldown_seconds

        # 2) 写 Redis 冷却(按 user_id 隔离)
        r = await self._get_redis()
        await r.set(
            COOLDOWN_KEY_TEMPLATE.format(user_id=user_id),
            "1",
            ex=self._cooldown_seconds,
        )

        # 3) 结构化审计日志
        log_event(
            step="handoff.request",
            action="handoff",
            user_id=user_id,
            task_id=task_id or java_task_id,
            anomaly=reason,
            java_task_id=java_task_id,
            cooldown_seconds=self._cooldown_seconds,
            cooldown_until=cooldown_until,
            java_endpoint=url,
        )

        logger.info(
            "[handoff] user={} reason={} java_task_id={} cooldown={}s",
            user_id,
            reason,
            java_task_id,
            self._cooldown_seconds,
        )

        return HandoffResponse(
            task_id=java_task_id,
            user_id=user_id,
            cooldown_until=cooldown_until,
            requested_at=requested_at,
        )

    async def is_in_cooldown(self, user_id: str) -> bool:
        """查询 user_id 是否还在冷却期 —— 状态机调度前应先检查。"""
        r = await self._get_redis()
        return bool(await r.exists(COOLDOWN_KEY_TEMPLATE.format(user_id=user_id)))

    async def close(self) -> None:
        """关闭底层 Redis 连接(FastAPI lifespan 末尾调用)。"""
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


__all__ = [
    "COOLDOWN_KEY_TEMPLATE",
    "HandoffRequester",
    "HandoffResponse",
]
