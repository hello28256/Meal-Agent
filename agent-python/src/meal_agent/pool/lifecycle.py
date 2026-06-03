"""池后台循环 — 心跳 reaper + 闲置 reaper(按 ADR 0005 §2)。

两条独立 asyncio Task,FastAPI lifespan 启动/停止。

为什么不用 cron / APScheduler?
- asyncio.create_task 已足够;依赖最少
- 心跳周期 5s / 闲置周期 60s,精度要求不高
- 任务挂掉会写 error 日志 + 自动重启

设计:
- 单 Pod 跑(每个 agent-python 实例都跑) — Redis 是单一权威源,谁先扫到谁标 DEAD,
  Lua / SET NX 已保证幂等
"""

from __future__ import annotations

import asyncio
import contextlib
import time

from loguru import logger

from meal_agent.config import settings
from meal_agent.pool.manager import EmulatorPoolManager, get_manager


class PoolLifecycle:
    """池后台维护循环 — 心跳 reaper + 闲置 reaper。"""

    def __init__(self, manager: EmulatorPoolManager | None = None) -> None:
        self._manager = manager or get_manager()
        self._stop = asyncio.Event()
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._dead_check_interval = float(settings.pool_heartbeat_interval_seconds)
        # 闲置回收频率比心跳慢 12 倍 — 60s 一次足够
        self._idle_check_interval = float(settings.pool_heartbeat_interval_seconds) * 12

    async def start(self) -> None:
        """启动两条循环。"""
        if self._heartbeat_task is not None:
            return
        self._stop.clear()
        self._heartbeat_task = asyncio.create_task(
            self._loop("heartbeat-reaper", self._dead_check_interval, self._reap_dead),
            name="pool-heartbeat-reaper",
        )
        self._idle_task = asyncio.create_task(
            self._loop("idle-reaper", self._idle_check_interval, self._reap_idle),
            name="pool-idle-reaper",
        )
        logger.info(
            "[pool.lifecycle] started — heartbeat every {}s, idle every {}s",
            self._dead_check_interval, self._idle_check_interval,
        )

    async def stop(self) -> None:
        """优雅停止 — 等当前一轮结束。"""
        self._stop.set()
        tasks = [t for t in (self._heartbeat_task, self._idle_task) if t is not None]
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._heartbeat_task = None
        self._idle_task = None
        await self._manager.close()
        logger.info("[pool.lifecycle] stopped")

    async def _loop(self, name: str, interval: float, fn) -> None:
        """通用循环外壳 — 兜住异常,避免静默挂掉。"""
        logger.info("[pool.lifecycle:{}] loop entered", name)
        while not self._stop.is_set():
            try:
                t0 = time.time()
                await fn()
                logger.debug(
                    "[pool.lifecycle:{}] tick done elapsed={:.3f}s",
                    name, time.time() - t0,
                )
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - 兜底,不能让循环死
                logger.exception("[pool.lifecycle:{}] tick failed: {}", name, e)
            # 用 wait_for + Event 实现可取消 sleep
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
            except TimeoutError:
                continue
        logger.info("[pool.lifecycle:{}] loop exited", name)

    async def _reap_dead(self) -> None:
        ids = await self._manager.reap_dead()
        if ids:
            logger.warning("[pool.lifecycle] marked DEAD: {}", ids)
            # TODO 阶段 4:通知 Java /api/v1/pool/slot_dead,触发任务重投 + 上层告警

    async def _reap_idle(self) -> None:
        ids = await self._manager.reap_idle()
        if ids:
            logger.info("[pool.lifecycle] marked DRAINING (idle): {}", ids)


# ---------------------------------------------------------------------------
# 模块单例 — FastAPI lifespan 用
# ---------------------------------------------------------------------------


_lifecycle: PoolLifecycle | None = None


async def start_pool_lifecycle() -> PoolLifecycle:
    """FastAPI lifespan 启动钩子。幂等。"""
    global _lifecycle
    if _lifecycle is None:
        _lifecycle = PoolLifecycle()
    await _lifecycle.start()
    return _lifecycle


async def stop_pool_lifecycle() -> None:
    """FastAPI lifespan 关闭钩子。"""
    global _lifecycle
    if _lifecycle is not None:
        await _lifecycle.stop()
        _lifecycle = None


__all__ = [
    "PoolLifecycle",
    "start_pool_lifecycle",
    "stop_pool_lifecycle",
]
