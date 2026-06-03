"""账号健康度降级决策（按 ADR 0006 §4 自动降级）。

决策:
- HEALTHY  → 正常调度
- RISKY    → 24h 冷却 + 调度频率降为 50%（冷却期内 check_cooldown 必返回暂停）
- CRITICAL → 7d 冷却 + 通知用户"建议更换美团账号"

冷却来源:
- Java 端写 Redis: ``risk:cooldown:<user_id>``  TTL 到期前不允许新任务
- 本模块只读（避免两端都写导致的状态机分裂）

为什么 Agent 端只读:
- 健康度评分逻辑（含滚动窗口、阈值判定）应该在 Java 端
- Agent 是执行者,Java 是决策者
- 写权分散会让"谁是真的 source of truth"难以定位
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum

import redis.asyncio as aioredis
from loguru import logger

from meal_agent.config import settings


# Redis cooldown key（Java 端负责写,本模块只读）
COOLDOWN_KEY_TEMPLATE = "risk:cooldown:{user_id}"


class HealthLevel(str, Enum):
    """账号健康度等级（与 Java 端 account_health.health 字段对齐）。"""

    HEALTHY = "HEALTHY"
    RISKY = "RISKY"
    CRITICAL = "CRITICAL"


@dataclass(slots=True)
class DegradationDecision:
    """降级决策（状态机消费）。"""

    should_pause: bool
    reason: str
    cooldown_until: float = 0.0
    level: str = HealthLevel.HEALTHY.value

    @property
    def is_paused(self) -> bool:
        return self.should_pause


class DegradationChecker:
    """降级检查器 — 状态机在启动 step 前调 ``check_cooldown``。

    用法:
        checker = DegradationChecker()
        decision = await checker.check_cooldown(user_id)
        if decision.should_pause:
            # 跳过本次任务,等待 cooldown_until
            ...
    """

    def __init__(self, redis_url: str | None = None) -> None:
        self._redis_url = redis_url or settings.redis_url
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

    async def check_cooldown(
        self,
        user_id: str,
        *,
        now: float | None = None,
    ) -> DegradationDecision:
        """查询 user 是否在冷却期。

        Returns:
            DegradationDecision:
                - should_pause=False: 健康,可继续
                - should_pause=True:  冷却中,cooldown_until 是恢复时间
        """
        ts = now if now is not None else time.time()
        r = await self._get_redis()
        key = COOLDOWN_KEY_TEMPLATE.format(user_id=user_id)

        try:
            ttl = await r.ttl(key)
        except aioredis.RedisError as e:
            # Redis 故障:fail-open（让任务继续,Java 端会兜底）
            logger.warning(
                "[degradation] Redis 查询失败,降级 fail-open user={} err={}",
                user_id, e,
            )
            return DegradationDecision(
                should_pause=False,
                reason=f"redis 异常,fail-open: {e}",
            )

        # Redis TTL 语义: -2 = key 不存在, -1 = 永不过期（不应出现）
        if ttl is None or ttl < 0:
            return DegradationDecision(
                should_pause=False,
                reason="无冷却",
            )

        cooldown_until = ts + ttl
        return DegradationDecision(
            should_pause=True,
            reason=f"健康度降级冷却中,剩余 {ttl}s",
            cooldown_until=cooldown_until,
            level=_decode_level_from_ttl(ttl),
        )

    async def get_health_level(
        self,
        user_id: str,
        *,
        now: float | None = None,
    ) -> HealthLevel:
        """从冷却 TTL 长度反推健康度（不调 Java,纯本地查 Redis）。

        阈值（与 Java 端对齐,ADR 0006 §4）:
            - CRITICAL: TTL > 24h（即 7d 冷却刚开始）
            - RISKY:     0 < TTL <= 24h
            - HEALTHY:   无 cooldown key
        """
        ts = now if now is not None else time.time()
        r = await self._get_redis()
        key = COOLDOWN_KEY_TEMPLATE.format(user_id=user_id)

        try:
            ttl = await r.ttl(key)
        except aioredis.RedisError as e:
            logger.warning(
                "[degradation] Redis 查询失败 user={} err={}", user_id, e,
            )
            return HealthLevel.HEALTHY  # fail-open

        return _decode_level_from_ttl(ttl) if ttl and ttl > 0 else HealthLevel.HEALTHY


def is_in_cooldown(decision: DegradationDecision) -> bool:
    """便捷判定:decision.should_pause 的语义糖。"""
    return decision.should_pause


# ---------------------------------------------------------------------------
# 内部
# ---------------------------------------------------------------------------

# 阈值（与 Java AccountHealthService 对齐）
_CRITICAL_TTL_THRESHOLD = 24 * 3600  # 24h = RISKY / CRITICAL 分界


def _decode_level_from_ttl(ttl: int | None) -> HealthLevel:
    if not ttl or ttl < 0:
        return HealthLevel.HEALTHY
    if ttl > _CRITICAL_TTL_THRESHOLD:
        return HealthLevel.CRITICAL
    return HealthLevel.RISKY


__all__ = [
    "COOLDOWN_KEY_TEMPLATE",
    "DegradationChecker",
    "DegradationDecision",
    "HealthLevel",
    "is_in_cooldown",
]
